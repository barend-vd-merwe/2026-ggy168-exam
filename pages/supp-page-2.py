import streamlit as st
import cv2 as cv
import pandas as pd
import numpy as np
from PIL import Image
from PIL.PngImagePlugin import PngInfo
import io
from io import BytesIO
from streamlit_image_zoom import image_zoom
import base64
from datetime import datetime
import yaml
from streamlit_gsheets import GSheetsConnection
from pathlib import Path
import custom_functions
import gc
from google.oauth2 import service_account
from googleapiclient.discovery import build
import textwrap
import gspread
import types
from datetime import date

BASE_DIR = Path(__file__).resolve().parent.parent
IMG_DIR = BASE_DIR / "images"
QUESTION_ROOT = st.secrets["question_pool_folder"]
PARAMS_ROOT = st.secrets["parameters_root_folder"]

@st.cache_resource(show_spinner="Establishing credentials...", max_entries=3, scope = "session")
def get_drive_service():
    credentials_dict = dict(st.secrets["gcp_service_account"])
    
    scopes = ["https://www.googleapis.com/auth/drive.readonly"]
    creds = service_account.Credentials.from_service_account_info(
        credentials_dict, scopes=scopes
    )
    return build("drive", "v3", credentials=creds)

@st.cache_data(show_spinner="Loading submission...", max_entries=3, scope = "session")
def process_submission(file_bytes):
    img_bytes = np.frombuffer(file_bytes, dtype=np.uint8)
    cv_img = cv.imdecode(img_bytes, cv.IMREAD_COLOR)

    _, disp_img = cv.imencode(".jpg", cv_img, [int(cv.IMWRITE_JPEG_QUALITY), 80])
    b64_str = base64.b64encode(disp_img).decode("utf-8")
    img_url = f"data:image/jpg;base64,{b64_str}"

    return cv_img, img_url

def find_item_id(service, name, parent_id, is_folder):
    query = f"name = '{name}' and '{parent_id}' in parents and trashed = false"
    
    if is_folder:
        query += " and mimeType = 'application/vnd.google-apps.folder'"
        
    results = service.files().list(
        q=query,
        fields="files(id, name)",
        pageSize=1
    ).execute()
    
    files = results.get("files", [])
    return files[0]["id"] if files else None

@st.cache_resource(show_spinner = "Loading required modules ...", max_entries = 3, scope = "session")
def load_module(module_name):
    service = get_drive_service()
    file_id = find_item_id(service, module_name, QUESTION_ROOT, is_folder = False)
    file_bytes = service.files().get_media(fileId = file_id).execute(num_retries = 3)
    file_str = file_bytes.decode("utf-8")

    module = types.ModuleType(module_name)
    exec(compile(file_str,
                 filename = f"gdrive:{module_name}", mode = "exec"), module.__dict__)
    return module

@st.cache_data(show_spinner = "Loading question parameters ...", max_entries = 3, scope = "session")
def load_parameters(file_name):
    service = get_drive_service()
    current_year = str(date.today().year)
    parent_folder = find_item_id(service, current_year, PARAMS_ROOT, is_folder = True)
    params_file_id = find_item_id(service, file_name, parent_folder, is_folder = False)
    
    file_bytes = service.files().get_media(fileId = params_file_id).execute(num_retries = 3)
    parameters = yaml.safe_load(file_bytes)

    return parameters

@st.cache_data(show_spinner = "Loading memo ...", max_entries = 3, scope = "session")
def load_solution():
    service = get_drive_service()
    solver = load_module("solver-functions.py")
    parameters = load_parameters("supp-exam.yaml")

    questions = {}

    for question, values in parameters.items():
        questions[question] = {
            "id" : values["id"],
            "parameters": values["parameters"]
        }

    for question, values in questions.items():
        template_folder_id = find_item_id(service,
                                          values["id"],
                                          QUESTION_ROOT,
                                          is_folder = True)
        if template_folder_id:
            meta_file_id = find_item_id(service,
                                        "meta.yaml",
                                        template_folder_id,
                                        is_folder = False)
            if meta_file_id:
                file_bytes = service.files().get_media(fileId = meta_file_id).execute()
                temp_yaml = yaml.safe_load(file_bytes)
                questions[question]["solver"] = temp_yaml["solver"]
                questions[question]["answer_fields"] = temp_yaml["answer_fields"]
    del temp_yaml
    gc.collect()

    answers = {}
    for question, values in questions.items():
        solver_name = values["solver"]
        solver_func = getattr(solver, solver_name)
        answers[question] = solver_func(values["parameters"])
    

    return questions, answers

@st.cache_resource(scope="session")
def get_google_sheet(name):
    credentials_dict = dict(st.secrets["gcp_service_account"])
    client = gspread.service_account_from_dict(credentials_dict)
    sheet_ref = st.secrets["sheets"][name]
    spreadsheet = client.open_by_url(sheet_ref)
    return spreadsheet.sheet1

@st.cache_resource(show_spinner = "Loading class list ...", max_entries = 3, scope = "session")
def load_class_list():
    class_list = get_google_sheet("class_list")
    return class_list

#@st.cache_resource(show_spinner = "Loading class list ...", max_entries = 3, scope = "session")
def retrieve_student(emplid):
    required_keys = ("emplid", "surname", "name")
    if any(key not in st.session_state for key in required_keys):
        st.session_state["emplid"] = class_list.col_values(1)
        headers = class_list.row_values(1)
        st.session_state["surname"] = headers.index("surname")
        st.session_state["name"] = headers.index("name")

    emplid_row_idx = st.session_state["emplid"].index(emplid) + 1
    surname_col_idx = st.session_state["surname"] + 1
    name_col_idx = st.session_state["name"] + 1

    surname = class_list.cell(emplid_row_idx, surname_col_idx).value
    name = class_list.cell(emplid_row_idx, name_col_idx).value

    return surname, name

def safe_float(val):
    try:
        return float(str(val).strip())
    except:
        return float("nan")

def grade_submission(img, emplid, surname, sname):
    _, memo = load_solution()
    # get submitted values
    sub_df = st.session_state["sub_df"]
    strips_sub = {
        "grade" : 0.0,
        "strip 1" :{
            "grade" : 0.0,
            "width" : {
                "grade" : 0.0,
                "sub" : safe_float(sub_df.loc[sub_df["strip"] == 1, "width"].item()),
                "ans" : safe_float(memo['question_7']['strip_1']['width']['answer']),
                "fc"  : safe_float(memo['question_7']['strip_1']['width']['full credit']),
                "pc"  : safe_float(memo['question_7']['strip_1']['width']['partial credit'])
            },
            "length": {
                "grade" : 0.0,
                "sub" : safe_float(sub_df.loc[sub_df["strip"] == 1, "length"].item()),
                "ans" : safe_float(memo['question_7']['strip_1']['length']['answer']),
                "fc"  : safe_float(memo['question_7']['strip_1']['length']['full credit']),
                "pc"  : safe_float(memo['question_7']['strip_1']['length']['partial credit'])
            },
            "area"  : {
                "grade" : 0.0,
                "sub" : safe_float(sub_df.loc[sub_df["strip"] == 1, "area"].item()),
                "ans" : safe_float(memo['question_7']['strip_1']['area']['answer']),
                "fc"  : safe_float(memo['question_7']['strip_1']['area']['full credit']),
                "pc"  : safe_float(memo['question_7']['strip_1']['area']['partial credit'])
            },
        },
        "strip 2" :{
            "grade" : 0.0,
            "width" : {
                "grade" : 0.0,
                "sub" : safe_float(sub_df.loc[sub_df["strip"] == 2, "width"].item()),
                "ans" : safe_float(memo['question_7']['strip_2']['width']['answer']),
                "fc"  : safe_float(memo['question_7']['strip_2']['width']['full credit']),
                "pc"  : safe_float(memo['question_7']['strip_2']['width']['partial credit'])
            },
            "length": {
                "grade" : 0.0,
                "sub" : safe_float(sub_df.loc[sub_df["strip"] == 2, "length"].item()),
                "ans" : safe_float(memo['question_7']['strip_2']['length']['answer']),
                "fc"  : safe_float(memo['question_7']['strip_2']['length']['full credit']),
                "pc"  : safe_float(memo['question_7']['strip_2']['length']['partial credit'])
            },
            "area"  : {
                "grade" : 0.0,
                "sub" : safe_float(sub_df.loc[sub_df["strip"] == 2, "area"].item()),
                "ans" : safe_float(memo['question_7']['strip_2']['area']['answer']),
                "fc"  : safe_float(memo['question_7']['strip_2']['area']['full credit']),
                "pc"  : safe_float(memo['question_7']['strip_2']['area']['partial credit'])
            },
        },
        "strip 3" :{
            "grade" : 0.0,
            "width" : {
                "grade" : 0.0,
                "sub" : safe_float(sub_df.loc[sub_df["strip"] == 3, "width"].item()),
                "ans" : safe_float(memo['question_7']['strip_3']['width']['answer']),
                "fc"  : safe_float(memo['question_7']['strip_3']['width']['full credit']),
                "pc"  : safe_float(memo['question_7']['strip_3']['width']['partial credit'])
            },
            "length": {
                "grade" : 0.0,
                "sub" : safe_float(sub_df.loc[sub_df["strip"] == 3, "length"].item()),
                "ans" : safe_float(memo['question_7']['strip_3']['length']['answer']),
                "fc"  : safe_float(memo['question_7']['strip_3']['length']['full credit']),
                "pc"  : safe_float(memo['question_7']['strip_3']['length']['partial credit'])
            },
            "area"  : {
                "grade" : 0.0,
                "sub" : safe_float(sub_df.loc[sub_df["strip"] == 3, "area"].item()),
                "ans" : safe_float(memo['question_7']['strip_3']['area']['answer']),
                "fc"  : safe_float(memo['question_7']['strip_3']['area']['full credit']),
                "pc"  : safe_float(memo['question_7']['strip_3']['area']['partial credit'])
            },
        },
        "strip 4" :{
            "grade" : 0.0,
            "width" : {
                "grade" : 0.0,
                "sub" : safe_float(sub_df.loc[sub_df["strip"] == 4, "width"].item()),
                "ans" : safe_float(memo['question_7']['strip_4']['width']['answer']),
                "fc"  : safe_float(memo['question_7']['strip_4']['width']['full credit']),
                "pc"  : safe_float(memo['question_7']['strip_4']['width']['partial credit'])
            },
            "length": {
                "grade" : 0.0,
                "sub" : safe_float(sub_df.loc[sub_df["strip"] == 4, "length"].item()),
                "ans" : safe_float(memo['question_7']['strip_4']['length']['answer']),
                "fc"  : safe_float(memo['question_7']['strip_4']['length']['full credit']),
                "pc"  : safe_float(memo['question_7']['strip_4']['length']['partial credit'])
            },
            "area"  : {
                "grade" : 0.0,
                "sub" : safe_float(sub_df.loc[sub_df["strip"] == 4, "area"].item()),
                "ans" : safe_float(memo['question_7']['strip_4']['area']['answer']),
                "fc"  : safe_float(memo['question_7']['strip_4']['area']['full credit']),
                "pc"  : safe_float(memo['question_7']['strip_4']['area']['partial credit'])
            },
        }
    }

    for name in strips_sub:
        if name == "grade":
            continue
        else:
            for dim in strips_sub[name]:
                if dim == "grade":
                    continue
                else:
                    grd = strips_sub[name][dim]['grade']
                    sub = strips_sub[name][dim]['sub']
                    ans = strips_sub[name][dim]['ans']
                    fc = strips_sub[name][dim]['fc']
                    pc = strips_sub[name][dim]['pc']

                    ans_range = [
                        (ans - fc, ans + fc, 1.0),
                        (ans - pc, ans + pc, 0.5)
                    ]

                    grd += next((grade for lower, upper, grade in ans_range if lower <= sub <= upper), 0.0)

                    strips_sub[name][dim]["grade"] = grd
                    strips_sub[name]['grade'] += grd
                    strips_sub['grade'] += grd

    ta_grd = 0.0
    ta_sub = safe_float(st.session_state["sub_ta"])
    ta_ans = safe_float(memo['question_7']['total area']['answer'])
    ta_fc = safe_float(memo['question_7']['total area']['full credit'])
    ta_pc = safe_float(memo['question_7']['total area']['partial credit'])
    
    ta_range = [
        (ta_ans - ta_fc, ta_ans + ta_fc, 1.0),
        (ta_ans - ta_pc, ta_ans + ta_pc, 0.5)
    ]

    ta_grd += next((grade for lower, upper, grade in ta_range if lower <= ta_sub <= upper), 0.0)

    if ta_grd > 0.0 and st.session_state["sub_ta_unt"] == "km²":
        ta_grd += 1.0

    wrk_grd = 0.0

    wrk = {
        "strip 1" : st.session_state["wrk_strip1"],
        "strip 2" : st.session_state["wrk_strip2"],
        "strip 3" : st.session_state["wrk_strip3"],
        "strip 4" : st.session_state["wrk_strip4"]
    }

    for strip in wrk:
        match wrk[strip]:
            case "Full Credit":
                wrk_grd += 2.0
            case "Partial Credit":
                wrk_grd += 1.0
            case "No Credit":
                wrk_grd += 0.0

    final_grd = safe_float(strips_sub["grade"]) + ta_grd + wrk_grd

    ws = get_google_sheet("special_exam")
    if "usernames" not in st.session_state:
        st.session_state["usernames"] = ws.col_values(3)
        headers = ws.row_values(1)
        st.session_state["target_col"] = headers.index("Special exam (Section B) [Total Pts: 22 Score] |3001124")

    row_idx = st.session_state["usernames"].index(emplid) + 1
    col_idx = st.session_state["target_col"] + 1
    ws.update_cell(row_idx, col_idx, safe_float(final_grd))

    cv.putText(img, str(final_grd),(425,227), cv.FONT_HERSHEY_SIMPLEX, 1.5, (0,0,255), 1)
    
    cv.putText(img, f"{sname} {surname}",(88,70), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)
    cv.putText(img,emplid,(962,71), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)

    cv.putText(img,str(strips_sub['strip 1']['grade']),(1161,283), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)
    cv.putText(img,str(strips_sub['strip 2']['grade']),(1161,314), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)
    cv.putText(img,str(strips_sub['strip 3']['grade']),(1161,346), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)
    cv.putText(img,str(strips_sub['strip 4']['grade']),(1161,377), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)
    cv.putText(img,str(ta_grd),(1161,417), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)
    cv.putText(img,str(wrk_grd),(1161,819), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)

    final_img_rgb = cv.cvtColor(img, cv.COLOR_BGR2RGB)
    final_img_pil = Image.fromarray(final_img_rgb)

    filename = f"graded-{surname}-{sname}-{emplid}.png"
    st.session_state["graded_filename"] = filename
    grader_timestamp = datetime.now().isoformat()
    meta_info = PngInfo()
    meta_info.add_text("Grader", st.session_state["graderName"].strip())
    meta_info.add_text("GradedAt", grader_timestamp)
    meta_info.add_text("final", str(final_grd))
    meta_info.add_text("table", str(strips_sub['grade']))
    meta_info.add_text("total", str(ta_grd))
    meta_info.add_text("work", str(wrk_grd))
    buffer = io.BytesIO()
    final_img_pil.save(buffer, format="PNG",
                       pnginfo=meta_info,
                       compress_level=1)

    st.session_state["graded_submission"] = buffer.getvalue()

    st.session_state["grade_toast"] = f"Successfully updated mark for {name}: {final_grd}"
    
def next_submission():
    st.session_state["script_index"] += 1
    st.session_state["editor_version"] += 1
    del st.session_state["graded_submission"]
    gc.collect()
    # ==============================
    st.session_state.update({
        "sub_ta" : "",
        "sub_ta_unt" : None,
        "wrk_strip1" : None,
        "wrk_strip2" : None,
        "wrk_strip3" : None,
        "wrk_strip4" : None,
        "download_complete" : False
    })
    # ==============================
    st.rerun(scope="app")

def clear_files():
    st.session_state["uploader_key"] += 1
    st.session_state["editor_version"] += 1
    del st.session_state["script_index"]
    if "graded_submission" in st.session_state:
        del st.session_state["graded_submission"]
    if "download_complete" in st.session_state:
        del st.session_state["download_complete"]
    
# ------------------------------------------------------------
@st.fragment
def render_grading_panel(img, emplid, surname, name, total_scripts):
    raw_table = [
        {"strip": 1, "length": None, "width": None, "area": None},
        {"strip": 2, "length": None, "width": None, "area": None},
        {"strip": 3, "length": None, "width": None, "area": None},
        {"strip": 4, "length": None, "width": None, "area": None}
    ]

    df = pd.DataFrame(raw_table)

    sub_df = st.data_editor(
        df,
        column_config = {
            "strip": st.column_config.NumberColumn(
                "Strip",
                disabled = True
            ),
            "length": st.column_config.TextColumn(
                "Length (km)",
                disabled = False,
                required = True
            ),
            "width": st.column_config.TextColumn(
                "Width (km)",
                disabled = False,
                required = True
            ),
            "area": st.column_config.TextColumn(
                "Area (km²)",
                disabled = False,
                required = True
            )
        },
        hide_index = True,
        width = "stretch",
        key = str(st.session_state["editor_version"])
    )

    st.session_state["sub_df"] = sub_df

    tot_col1, tot_col2 = st.columns(2)

    with tot_col1:
        st.text_input("Total Area", key = "sub_ta")

    with tot_col2:
        st.pills("Units",
                 ["km²", "Incorrect units"],
                 key = "sub_ta_unt")

    st.markdown("**Work Shown**")

    st.pills("Strip 1",
                 ["Full Credit", "Partial Credit", "No Credit"],
                 key = "wrk_strip1")
        
    st.pills("Strip 2",
                 ["Full Credit", "Partial Credit", "No Credit"],
                 key = "wrk_strip2")

    st.pills("Strip 3",
                 ["Full Credit", "Partial Credit", "No Credit"],
                 key = "wrk_strip3")

    st.pills("Strip 4",
                 ["Full Credit", "Partial Credit","No Credit"],
                 key = "wrk_strip4")

    st.divider()

    fin_c1, fin_c2, fin_c3 = st.columns(3, vertical_alignment = "center")

    with fin_c1:
        st.button("Grade",
                  on_click = grade_submission,
                  args=(img.copy(), emplid, surname, name),
                  key = "grade_btn")

    if "graded_submission" in st.session_state:
        with fin_c2:
            downloaded = st.download_button(label = "Download",
                                            data = st.session_state["graded_submission"],
                                            file_name = st.session_state["graded_filename"],
                                            mime = "image/png",
                                            key = "download_btn")
            if downloaded:
                st.session_state["download_complete"] = True

    if st.session_state["script_index"] < total_scripts - 1 and st.session_state["download_complete"]:
        with fin_c3:
            st.button("Next Submission",
                      on_click = next_submission,
                      key = "next_btn")

    if "grade_toast" in st.session_state:
        st.toast(st.session_state.pop("grade_toast"), icon="\u2705")

# ------------------------------------------------------------
st.set_page_config(layout="wide")

st.markdown(
    """
    <style>
    /* 1. Add Tuks Red border strip across the top of the app */
    header[data-testid="stHeader"] {
        border-top: 5px solid #D12631 !important;
    }

    /* 2. Style primary headers with UP Navy Blue */
    h1, h2, h3 {
        color: #002B49 !important;
    }

    /* 3. Style Sidebar header with a Gold bottom accent */
    [data-testid="stSidebar"] h1, [data-testid="stSidebar"] h2 {
        border-bottom: 2px solid #E8A800;
        padding-bottom: 5px;
    }

    /* Custom utility classes */
    .tuks-red { color: #D12631; font-weight: bold; }
    .up-gold { color: #E8A800; font-weight: bold; }

    /* Style buttons */
    .st-key-grade_btn button:not(:disabled) {
    background-color: #00406B !important;
    color: #FFFFFF !important;
    border: none !important;
    }

    .st-key-download_btn button:not(:disabled) {
    background-color: #F5B814 !important;
    color: #002B49 !important;
    font-weight: 600 !important;
    border: none !important;
    }

    .st-key-next_btn button:not(:disabled) {
    background-color: #E03540 !important;
    color: #FFFFFF !important;
    font-weight: 600 !important;
    border: none !important;
    }
    </style>
""",
    unsafe_allow_html=True,
)

title_col1, title_col2= st.columns(2)
with title_col1:
    st.image(IMG_DIR / "ggy168-module-banner.png")

with title_col2:
    st.title("GGY 168 — Introduction to Physical Geography")
    st.header("Supplementary Exam")
    st.subheader("Section B")

with st.expander("Instructions", expanded = False):
    st.markdown("""
    1. Enter your name in the provided space.
    2. Load the student submission.
    3. If there is an error during loading, refresh your browser window and try again.
    4. If it still doesn't work, send me an email with the student's details and move on to the next submission.
    5. Verify that the name on the submission matches the name of the file.
    6. Transfer the answers on the submission to the spaces provided.
    7. **DON'T** use commas for decimal marks. Please use a full-stop.
    9. When you are done, press the grade button.
    10. Download the graded submission and store it in a separate folder. **DON'T** change the filename.
    """)

if "script_index" not in st.session_state:
    st.session_state["script_index"] = 0

if "uploader_key" not in st.session_state:
    st.session_state["uploader_key"] = 100

if "editor_version" not in st.session_state:
    st.session_state["editor_version"] = 200

if "download_complete" not in st.session_state:
    st.session_state["download_complete"] = False

# load class list and submission
with st.sidebar:
    uploaded_files = st.file_uploader("Select the student submission",
                                      type = ["png"],
                                      accept_multiple_files = True,
                                      key = str(st.session_state["uploader_key"]))
    st.button("Clear", on_click = clear_files)

grader = st.session_state.get("graderName", "")
usr_pin = st.session_state.get("user_pin", "")
usr_pin = st.session_state["user_pin"]
gizelle_pin = st.secrets.get("gizelle_pin")
barend_pin = st.secrets.get("barend_pin")

if uploaded_files and grader.strip() and (usr_pin == gizelle_pin or usr_pin == barend_pin):
    total_scripts = len(uploaded_files)
    current_script = st.session_state["script_index"] + 1
    progress = min(current_script / total_scripts, 1.0)
    st.progress(progress)

    # generate memo
    questions, memo = load_solution()

    # extract student details from img filename
    image = uploaded_files[st.session_state["script_index"]]
    filename = image.name
    filename = filename.replace(".png","")
    *_, emplid = filename.split("-")

    class_list = load_class_list()

    surname, name = retrieve_student(emplid)

    img, img_url = process_submission(image.getvalue())

    tab_1, tab_2 = st.tabs(["Submission", "Memo"])

    with tab_1:
        col1, col2 = st.columns(2)

        with col1:
            custom_functions.submission_viewer(img_url, height = 700)

        with col2:
            render_grading_panel(img, emplid, surname, name, total_scripts)

    with tab_2:
        _, memo = load_solution()
        with st.container(height = 700):
            for name in memo['question_7']:
                if name == "total area":
                    continue
                else:
                    st.markdown(f"*{name}*")
                    st.json({
                        "Width" : {
                            "Answer" : memo['question_7'][name]["width"]['answer'],
                            "Full credit" : memo['question_7'][name]["width"]['full credit'],
                            "Partial credit" : memo['question_7'][name]["width"]['partial credit'],
                        },
                        "Length" : {
                            "Answer" : memo['question_7'][name]["length"]['answer'],
                            "Full credit" : memo['question_7'][name]["length"]['full credit'],
                            "Partial credit" : memo['question_7'][name]["length"]['partial credit'],
                        },
                        "Area" : {
                            "Answer" : memo['question_7'][name]["area"]['answer'],
                            "Full credit" : memo['question_7'][name]["area"]['full credit'],
                            "Partial credit" : memo['question_7'][name]["area"]['partial credit'],
                        }
                    })
                    
            st.markdown("Total area")
            st.json({
                "Answer" : memo['question_7']['total area']['answer'],
                "Full credit" : memo['question_7']['total area']['full credit'],
                "Partial credit" : memo['question_7']['total area']['partial credit']
            })

            
