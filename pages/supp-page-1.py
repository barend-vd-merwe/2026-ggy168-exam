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

def q1_blank():
    if st.session_state["q1_toggle"]:
        st.session_state.update({
            "q1_val" : "0",
            "q1_unt" : "Incorrect unit"
        })
    else:
        st.session_state.update({
            "q1_val" : "",
            "q1_unt" : None
        })

def q2_blank():
    if st.session_state["q2_toggle"]:
        st.session_state.update({
            "q2_val" : "0",
            "q2_unt" : "Incorrect unit"
        })
    else:
        st.session_state.update({
            "q2_val" : "",
            "q2_unt" : None
        })
        
def q3_blank():
    if st.session_state["q3_toggle"]:
        st.session_state.update({
            "q3_ora_dis" : "0",
            "q3_vaa_dis" : "0",
            "q3_ans" : "Blank",
            "q3_ora_unt" : "Incorrect unit",
            "q3_vaa_unt" : "Incorrect unit",
            "q3_mot" : "No Credit"
            
        })
    else:
        st.session_state.update({
            "q3_ora_dis" : "",
            "q3_vaa_dis" : "",
            "q3_ans" : None,
            "q3_ora_unt" : None,
            "q3_vaa_unt" : None,
            "q3_mot" : None
        })

def q4_blank():
    if st.session_state["q4_toggle"]:
        st.session_state.update({
            "q4_dra_down" : "0",
            "q4_cha_down" : "0",
            "q4_ans" : "Blank",
            "q4_dra_unt" : "Incorrect unit",
            "q4_cha_unt" : "Incorrect unit",
            "q4_mot" : "No Credit"
        })
    else:
        st.session_state.update({
            "q4_dra_down" : "",
            "q4_cha_down" : "",
            "q4_ans" : None,
            "q4_dra_unt" : None,
            "q4_cha_unt" : None,
            "q4_mot" : None
        })

def q5_blank():
    if st.session_state["q5_toggle"]:
        st.session_state.update({
            "q5_mr_val" : "0",
            "q5_md_val" : "0",
            "q5_mr_unt" : "Incorrect unit",
            "q5_md_unt" : "Incorrect unit",
            "q5_mot" : "No Credit"
        })
    else:
        st.session_state.update({
            "q5_mr_val" : "",
            "q5_md_val" : "",
            "q5_mr_unt" : None,
            "q5_md_unt" : None,
            "q5_mot" : None
        })

def q6_blank():
    if st.session_state["q6_toggle"]:
        st.session_state.update({
            "q6_sub_ans" : "0",
            "q6_sub_wrk" : "No Credit"
        })
    else:
        st.session_state.update({
            "q6_sub_ans" : "",
            "q6_sub_wrk" : None
        })
        
def grade_submission(img, emplid, surname, name):
    _, memo = load_solution()
    # question 1
    q1_grd = 0.0
    q1_sub_ans = safe_float(st.session_state["q1_val"])
    q1_sub_unt = st.session_state["q1_unt"]
    q1_ans = safe_float(memo['question_1']['shelterbelt_interval'])
    q1_fc = safe_float(memo['question_1']['full_credit'])
    q1_pc = safe_float(memo['question_1']['partial_credit'])

    q1_range = [
        (q1_ans - q1_fc, q1_ans + q1_fc, 3.0),
        (q1_ans - q1_pc, q1_ans + q1_pc, 1.5)
    ]

    q1_grd += next((grade for lower, upper, grade in q1_range if lower <= q1_sub_ans <= upper), 0.0)

    if q1_grd > 0 and st.session_state["q1_unt"] == "m":
        q1_grd += 1.0

    # question 2
    q2_grd = 0.0
    q2_sub_ans = safe_float(st.session_state["q2_val"])
    q2_ans = safe_float(memo['question_2']['cross sectional area'])
    q2_fc = safe_float(memo['question_2']['full credit'])
    q2_pc = safe_float(memo['question_2']['partial credit'])

    q2_range = [
        (q2_ans - q2_fc, q2_ans + q2_fc, 3.0),
        (q2_ans - q2_pc, q2_ans + q2_pc, 1.5)
    ]

    q2_grd += next((grade for lower, upper, grade in q2_range if lower <= q2_sub_ans <= upper), 0.0)

    if q2_grd > 0.0 and st.session_state["q2_unt"] == "cm²":
        q2_grd += 1.0

    # question 3
    q3_grd = 0.0
    q3_ora_grd = 0.0
    q3_vaa_grd = 0.0
    q3_ora_sub = safe_float(st.session_state["q3_ora_dis"])
    q3_vaa_sub = safe_float(st.session_state["q3_vaa_dis"])
    q3_ora_ans = safe_float(memo['question_3']['Orange River']['discharge'])
    q3_ora_fc = safe_float(memo['question_3']['Orange River']['full credit'])
    q3_ora_pc = safe_float(memo['question_3']['Orange River']['partial credit'])
    q3_vaa_ans = safe_float(memo['question_3']['Vaal River']['discharge'])
    q3_vaa_fc = safe_float(memo['question_3']['Vaal River']['full credit'])
    q3_vaa_pc = safe_float(memo['question_3']['Vaal River']['partial credit'])

    q3_ora_range = [
        (q3_ora_ans - q3_ora_fc, q3_ora_ans + q3_ora_fc, 1.0),
        (q3_ora_ans - q3_ora_pc, q3_ora_ans + q3_ora_pc, 0.5)
    ]

    q3_vaa_range = [
        (q3_vaa_ans - q3_vaa_fc, q3_vaa_ans + q3_vaa_fc, 1.0),
        (q3_vaa_ans - q3_vaa_pc, q3_vaa_ans + q3_vaa_pc, 0.5)
    ]

    q3_ora_grd += next((grade for lower, upper, grade in q3_ora_range if lower <= q3_ora_sub <= upper), 0.0)

    if q3_ora_grd > 0.0 and st.session_state["q3_ora_unt"] == "m³/s":
        q3_ora_grd += 1.0

    q3_vaa_grd += next((grade for lower, upper, grade in q3_vaa_range if lower <= q3_vaa_sub <= upper), 0.0)

    if q3_vaa_grd > 0.0 and st.session_state["q3_vaa_unt"] == "m³/s":
        q3_vaa_grd += 1.0

    q3_grd = q3_ora_grd + q3_vaa_grd

    match st.session_state["q3_ans"]:
        case "Orange River" if q3_ora_sub > q3_vaa_sub:
            q3_grd += 1.0
        case "Vaal River" if q3_vaa_sub > q3_ora_sub:
            q3_grd += 1.0
    
    match st.session_state["q3_mot"]:
        case "Full Credit":
            q3_grd += 1.0
        case "Partial Credit":
            q3_grd += 0.5
        case "No Credit":
            q3_grd += 0.0

    # question 4
    q4_grd = 0.0
    q4_dra_grd = 0.0
    q4_cha_grd = 0.0

    q4_dra_sub = safe_float(st.session_state["q4_dra_down"])
    q4_cha_sub = safe_float(st.session_state["q4_cha_down"])
    q4_dra_ans = safe_float(memo['question_4']['the Drakensberg Ecarpment']['downslope force'])
    q4_dra_fc = safe_float(memo['question_4']['the Drakensberg Ecarpment']['full credit'])
    q4_dra_pc = safe_float(memo['question_4']['the Drakensberg Ecarpment']['partial credit'])
    q4_cha_ans = safe_float(memo['question_4']["Chapman's Peak"]['downslope force'])
    q4_cha_fc = safe_float(memo['question_4']["Chapman's Peak"]['full credit'])
    q4_cha_pc = safe_float(memo['question_4']["Chapman's Peak"]['partial credit'])

    q4_dra_range = [
        (q4_dra_ans - q4_dra_fc, q4_dra_ans + q4_dra_fc, 1.0),
        (q4_dra_ans - q4_dra_pc, q4_dra_ans + q4_dra_pc, 0.5)
    ]

    q4_cha_range = [
        (q4_cha_ans - q4_cha_fc, q4_cha_ans + q4_cha_fc, 1.0),
        (q4_cha_ans - q4_cha_pc, q4_cha_ans + q4_cha_pc, 0.5)
    ]

    if st.session_state["q4_dra_unt"] == "kN":
        q4_dra_sub *= 1000.0

    if st.session_state["q4_cha_unt"] == "kN":
        q4_cha_sub *= 1000.0

    q4_dra_grd += next((grade for lower, upper, grade in q4_dra_range if lower <= q4_dra_sub <= upper), 0.0)
    
    q4_cha_grd += next((grade for lower, upper, grade in q4_cha_range if lower <= q4_cha_sub <= upper), 0.0)

    q4_grd = q4_dra_grd + q4_cha_grd

    if st.session_state["q4_ans"] == "Chapman's Peak":
        q4_grd += 1.0

    match st.session_state["q4_mot"]:
        case "Full Credit":
            q4_grd += 1.0
        case "Partial Credit":
            q4_grd += 0.5
        case "No Credit":
            q4_grd += 0.0

    # question 5
    q5_mr_grd = 0.0
    q5_md_grd = 0.0
    q5_grd = 0.0
    
    q5_mr_sub = safe_float(st.session_state["q5_mr_val"])
    q5_md_sub = safe_float(st.session_state["q5_md_val"])
    q5_mr_ans = safe_float(memo['question_5']['migration rate'])
    q5_mr_fc = safe_float(memo['question_5']['fc migration rate'])
    q5_mr_pc = safe_float(memo['question_5']['pc migration rate'])
    q5_md_ans = safe_float(memo['question_5']['distance migrated'])
    q5_md_fc = safe_float(memo['question_5']['fc distance migrated'])
    q5_md_pc = safe_float(memo['question_5']['pc distance migrated'])

    q5_mr_range = [
        (q5_mr_ans - q5_mr_fc, q5_mr_ans + q5_mr_fc, 1.0),
        (q5_mr_ans - q5_mr_pc, q5_mr_ans + q5_mr_pc, 0.5)
    ]

    q5_md_range = [
        (q5_md_ans - q5_md_fc, q5_md_ans + q5_md_fc, 1.0),
        (q5_md_ans - q5_md_pc, q5_md_ans + q5_md_pc, 0.05)
    ]

    q5_mr_grd += next((grade for lower, upper, grade in q5_mr_range if lower <= q5_mr_sub <= upper), 0.0)

    if q5_mr_grd > 0 and st.session_state["q5_mr_unt"] == "m/year":
        q5_mr_grd += 0.5

    q5_md_grd += next((grade for lower, upper, grade in q5_md_range if lower <= q5_md_sub <= upper), 0.0)

    if q5_md_grd >0 and st.session_state["q5_md_unt"] == "m":
        q5_md_grd += 0.5

    q5_grd = q5_mr_grd + q5_md_grd

    match st.session_state["q5_mot"]:
        case "Full Credit":
            q5_grd += 1.0
        case "Partial Credit":
            q5_grd += 0.5
        case "No Credit":
            q5_grd += 0.0

    # question 6
    q6_grd = 0.0
    q6_val_grd = 0.0
    q6_wrk_grd = 0.0
    q6_sub = safe_float(st.session_state["q6_sub_ans"])
    q6_ans = safe_float(memo['question_6']['Strahler']['number'])

    if q6_sub == q6_ans:
        q6_val_grd += 1.0

    match st.session_state["q6_sub_wrk"]:
        case "Full Credit":
            q6_wrk_grd += 1.0
        case "Partial Credit":
            q6_wrk_grd += 0.5
        case "No Credit":
            q6_wrk_grd += 0.0

    q6_grd = q6_val_grd + q6_wrk_grd

    final_grd = q1_grd + q2_grd + q3_grd + q4_grd + q5_grd + q6_grd

    ws = get_google_sheet("special_exam")
    if "usernames" not in st.session_state:
        st.session_state["usernames"] = ws.col_values(3)
        headers = ws.row_values(1)
        st.session_state["target_col"] = headers.index("Special exam (Section A) [Total Pts: 24 Score] |3001123")

    row_idx = st.session_state["usernames"].index(emplid) + 1
    col_idx = st.session_state["target_col"] + 1
    ws.update_cell(row_idx, col_idx, safe_float(final_grd))

    cv.putText(img, str(final_grd),(425,227), cv.FONT_HERSHEY_SIMPLEX, 1.5, (0,0,255), 1)
    
    cv.putText(img, f"{name} {surname}",(88,70), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)
    cv.putText(img,emplid,(962,71), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)

    cv.putText(img,str(q1_grd),(1130,169), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)
    cv.putText(img,str(q2_grd),(1151,219), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)
    cv.putText(img,str(q3_grd),(1151,303), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)
    cv.putText(img,str(q4_grd),(1151,486), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)
    cv.putText(img,str(q5_grd),(1151,698), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)
    cv.putText(img,str(q6_val_grd),(1151,863), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)
    cv.putText(img,str(q6_wrk_grd),(1151,944), cv.FONT_HERSHEY_SIMPLEX, 1.0, (0,0,255), 1)

    final_img_rgb = cv.cvtColor(img, cv.COLOR_BGR2RGB)
    final_img_pil = Image.fromarray(final_img_rgb)

    filename = f"graded-{surname}-{name}-{emplid}.png"
    st.session_state["graded_filename"] = filename
    grader_timestamp = datetime.now().isoformat()
    meta_info = PngInfo()
    meta_info.add_text("Grader", st.session_state["graderName"].strip())
    meta_info.add_text("GradedAt", grader_timestamp)
    meta_info.add_text("final", str(final_grd))
    meta_info.add_text("q1", str(q1_grd))
    meta_info.add_text("q2", str(q2_grd))
    meta_info.add_text("q3", str(q3_grd))
    meta_info.add_text("q4", str(q4_grd))
    meta_info.add_text("q5", str(q5_grd))
    meta_info.add_text("q6", str(q6_grd))
    buffer = io.BytesIO()
    final_img_pil.save(buffer, format="PNG",
                       pnginfo=meta_info,
                       compress_level=1)

    st.session_state["graded_submission"] = buffer.getvalue()

    st.session_state["grade_toast"] = f"Successfully updated mark for {name}: {final_grd}"

def next_submission():
    st.session_state["script_index"] += 1
    del st.session_state["graded_submission"]
    # ==============================
    st.session_state.update({
        "q1_val" : "",
        "q1_unt" : None,
        "q2_val" : "",
        "q2_unt" : None,
        "q3_ora_dis" : "",
        "q3_vaa_dis" : "",
        "q3_ans" : None,
        "q3_ora_unt" : None,
        "q3_vaa_unt" : None,
        "q3_mot" : None,
        "q4_dra_down" : "",
        "q4_cha_down" : "",
        "q4_ans" : None,
        "q4_dra_unt" : None,
        "q4_cha_unt" : None,
        "q4_mot" : None,
        "q5_mr_val" : "",
        "q5_md_val" : "",
        "q5_mr_unt" : None,
        "q5_md_unt" : None,
        "q5_mot" : None,
        "q6_sub_ans" : "",
        "q6_sub_wrk" : None,
        "download_complete" : False,
        "q1_toggle" : False,
        "q2_toggle" : False,
        "q3_toggle" : False,
        "q4_toggle" : False,
        "q5_toggle" : False,
        "q6_toggle" : False
    })
    # ==============================
    st.rerun(scope="app")


def clear_files():
    st.session_state["uploader_key"] += 1
    del st.session_state["script_index"]
    if "graded_submission" in st.session_state:
        del st.session_state["graded_submission"]
    
# ------------------------------------------------------------
@st.fragment
def render_grading_panel(img, emplid, surname, name, total_scripts):    
    with st.container(height = 700):
        q1_col1, q1_col2 = st.columns(2)

        with q1_col1:
            st.markdown("**Question 1**")
            st.text_input("Shelterbelt interval",
                          key = "q1_val")

        with q1_col2:
            st.toggle("Blank",
                      value = False,
                      on_change = q1_blank,
                      key = "q1_toggle")
            st.pills("Units",
                     ["m", "Incorrect unit"],
                     key = "q1_unt")

        st.divider()

        q2_col1, q2_col2 = st.columns(2)

        with q2_col1:
            st.markdown("**Question 2**")
            st.text_input("Cross-sectional area",
                          key = "q2_val")

        with q2_col2:
            st.toggle("Blank",
                      value = False,
                      on_change = q2_blank,
                      key = "q2_toggle")
            st.pills("Units",
                     ["cm²", "Incorrect unit"],
                     key = "q2_unt")

        st.divider()

        r1_q3_c1, r1_q3_c2 = st.columns(2, vertical_alignment = "center")
        r2_q3_c1, r2_q3_c2 = st.columns(2, vertical_alignment = "center")
        r3_q3_c1, r3_q3_c2 = st.columns(2, vertical_alignment = "center")
        r4_q3_c1, r4_q3_c2 = st.columns(2, vertical_alignment = "center")

        with r1_q3_c1:
            st.markdown("**Question 3**")
            
        with r2_q3_c1:
            st.text_input("Orange River Discharge",
                          key = "q3_ora_dis")
        with r3_q3_c1:
            st.text_input("Vaal River Discharge",
                          key = "q3_vaa_dis")
        with r4_q3_c1:
            st.pills("Answer",
                     ["Orange River", "Vaal River", "Blank"],
                     key = "q3_ans")

        with r1_q3_c2:
            st.toggle("Blank",
                      value = False,
                      on_change = q3_blank,
                      key = "q3_toggle")
        with r2_q3_c2:
            st.pills("Units",
                     ["m³/s", "Incorrect unit"],
                     key = "q3_ora_unt")
        with r3_q3_c2:
            st.pills("Units",
                     ["m³/s", "Incorrect unit"],
                     key = "q3_vaa_unt")
        with r4_q3_c2:
            st.pills("Motivation",
                     ["Full Credit", "Partial Credit", "No Credit"],
                     key = "q3_mot")

        st.divider()

        r1_q4_c1, r1_q4_c2 = st.columns(2, vertical_alignment = "center")
        r2_q4_c1, r2_q4_c2 = st.columns(2, vertical_alignment = "center")
        r3_q4_c1, r3_q4_c2 = st.columns(2, vertical_alignment = "center")
        r4_q4_c1, r4_q4_c2 = st.columns(2, vertical_alignment = "center")

        with r1_q4_c1:
            st.markdown("**Question 4**")

        with r2_q4_c1:
            st.text_input("Downslope Force (Drakensberg Escarpment)",
                          key = "q4_dra_down")

        with r3_q4_c1:
            st.text_input("Downslope Force (Chapman's Peak)",
                          key = "q4_cha_down")

        with r4_q4_c1:
            st.pills("Answer",
                     ["Drakensberg Escarpment","Chapman's Peak", "Blank"],
                     key = "q4_ans",
                     width = "stretch")

        with r1_q4_c2:
            st.toggle("Blank",
                      value = False,
                      on_change = q4_blank,
                      key = "q4_toggle")
            
        with r2_q4_c2:
            st.pills("Units",
                     ["N", "kN", "Incorrect unit"],
                     key = "q4_dra_unt")

        with r3_q4_c2:
            st.pills("Units",
                     ["N", "kN", "Incorrect unit"],
                     key = "q4_cha_unt")

        with r4_q4_c2:
            st.pills("Motivation",
                     ["Full Credit", "Partial Credit", "No Credit"],
                     key = "q4_mot")

        st.divider()

        r1_q5_c1, r1_q5_c2 = st.columns(2, vertical_alignment = "center")
        r2_q5_c1, r2_q5_c2 = st.columns(2, vertical_alignment = "center")
        r3_q5_c1, r3_q5_c2 = st.columns(2, vertical_alignment = "center")

        with r1_q5_c1:
            st.markdown("**Question 5**")
            
        with r2_q5_c1:
            st.text_input("Barchan migration rate",
                          key = "q5_mr_val")
        with r3_q5_c1:
            st.text_input("Answer",
                          key = "q5_md_val")

        with r1_q5_c2:
            st.toggle("Blank",
                      value = False,
                      on_change = q5_blank,
                      key = "q5_toggle")
            
        with r2_q5_c2:
            st.pills("Units",
                     ["m/year", "Incorrect unit"],
                     key = "q5_mr_unt")

        with r3_q5_c2:
            st.pills("Units",
                     ["m", "Incorrect unit"],
                     key = "q5_md_unt")

        st.pills("Motivation",
                 ["Full Credit", "Partial Credit", "No Credit"],
                 key = "q5_mot")

        st.divider()

        with st.container(horizontal = True):
            st.markdown("**Question 6**")

            st.toggle("Blank",
                          value = False,
                          on_change = q6_blank,
                          key = "q6_toggle")

        with st.container(horizontal = True):

            st.text_input("Strahler Number",
                              key = "q6_sub_ans")

            st.pills("Work Shown",
                         ["Full Credit", "Partial Credit", "No Credit"],
                         key = "q6_sub_wrk")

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
    st.subheader("Section A")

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

            st.markdown("**Question 1**")
            st.json({
                "Shelterbelt interval" : f"{round(memo['question_1']['shelterbelt_interval'], 4)} m",
                "Full credit" : f"± {round(memo['question_1']['full_credit'], 4)}",
                "Partial credit" :f"± {round(memo['question_1']['partial_credit'], 4)}"
            })

            st.markdown("**Question 2**")
            st.json({
                "Cross ectional area" : f"{round(memo['question_2']['cross sectional area'], 4)} cm²",
                "Full credit" : f"± {round(memo['question_2']['full credit'], 4)}",
                "Partial credit" :f"± {round(memo['question_2']['partial credit'], 4)}"
            })

            st.markdown("**Question 3**")
            for name in memo["question_3"]:
                if name == "ans":
                    continue
                else:
                    st.json({
                        name : f"{round(memo['question_3'][name]['discharge'], 4)} m³/s",
                        "Full credit" : f"± {round(memo['question_3'][name]['full credit'], 4)}",
                        "Partial credit" : f"± {round(memo['question_3'][name]['partial credit'], 4)}"
                    })

            st.table({
                "Answer" : memo["question_3"]["ans"]
            })

            st.markdown("**Question 4**")
            for name in memo["question_4"]:
                if name == "ans":
                    continue
                else:
                    st.json({
                        name : f"{memo['question_4'][name]['downslope force']} N",
                        "Full credit" : f"± {round(memo['question_4'][name]['full credit'], 4)}",
                        "Partial credit" : f"± {round(memo['question_4'][name]['partial credit'], 4)}"
                    })

            st.table({
                "Answer" : memo["question_4"]["ans"]
            })

            st.markdown("**Question 5**")
            st.json({
                "Migration rate": f"{memo['question_5']['migration rate']} m/year",
                "Full credit": f"± {round(memo['question_5']['fc migration rate'], 4)}",
                "Partial credit": f"± {round(memo['question_5']['pc migration rate'], 4)}"
            })

            st.json({
                "Distance migrated": f"{memo['question_5']['distance migrated']} m/year",
                "Full credit": f"± {round(memo['question_5']['fc distance migrated'], 4)}",
                "Partial credit": f"± {round(memo['question_5']['pc distance migrated'], 4)}"
            })

            st.table({
                "Answer" : memo['question_5']['ans']
            })

            st.markdown("**Question 6**")
            for name in memo["question_6"]:
                st.json({
                    name : memo['question_6'][name]['number']
                })
