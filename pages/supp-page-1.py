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

    del cv_img
    gc.collect()

    return disp_img, img_url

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
    
def grade_submission():
    pass

def next_submission():
    st.session_state["script_index"] += 1
    del st.session_state["graded_submission"]
    st.session_state.update({
        "download_complete" : "False"
    })
    # ==============================
    
    # ==============================


def clear_files():
    st.session_state["uploader_key"] += 1
    del st.session_state["script_index"]
    if "graded_submission" in st.session_state:
        del st.session_state["graded_submission"]
    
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
    _ , *surname_parts, name, emplid = filename.split("-")
    surname = " ".join(surname_parts)
    st.session_state["student_name"] = f"{name} {surname}"

    img, img_url = process_submission(image.getvalue())

    tab_1, tab_2 = st.tabs(["Submission", "Memo"])

    with tab_1:
        col1, col2 = st.columns(2)

        with col1:
            custom_functions.submission_viewer(img_url, height = 700)

        with col2:
            with st.container(height = 700):
                st.markdown("**Question 1**")

                q1_col1, q1_col2 = st.columns(2)

                with q1_col1:
                    st.text_input("Shelterbelt interval",
                                  key = "q1_val")

                with q1_col2:
                    st.pills("Units",
                             ["m", "None"],
                             key = "q1_unt")

                st.divider()

                st.markdown("**Question 2**")

                q2_col1, q2_col2 = st.columns(2)

                with q2_col1:
                    st.text_input("Cross-sectional area",
                                  key = "q2_val")

                with q2_col2:
                    st.pills("Units",
                             ["cm²", "None"],
                             key = "q2_unt")

                st.divider()

                st.markdown("**Question 3**")

                r1_q3_c1, r1_q3_c2 = st.columns(2, vertical_alignment = "center")
                r2_q3_c1, r2_q3_c2 = st.columns(2, vertical_alignment = "center")
                r3_q3_c1, r3_q3_c2 = st.columns(2, vertical_alignment = "center")

                with r1_q3_c1:
                    st.text_input("Orange River Discharge",
                                  key = "q3_ora_dis")
                with r2_q3_c1:
                    st.text_input("Vaal River Discharge",
                                  key = "q3_vaa_dis")
                with r3_q3_c1:
                    st.pills("Answer",
                             ["Orange River", "Vaal River"],
                             key = "q3_ans")

                with r1_q3_c2:
                    st.pills("Units",
                             ["cm³/s", "None"],
                             key = "q3_ora_unt")
                with r2_q3_c2:
                    st.pills("Units",
                             ["cm³/s", "None"],
                             key = "q3_vaa_unt")
                with r3_q3_c2:
                    st.pills("Motivation",
                             ["Full Credit", "Partial Credit", "No Credit"],
                             key = "q3_mot")

                st.divider()

                st.markdown("**Question 4**")

                r1_q4_c1, r1_q4_c2 = st.columns(2, vertical_alignment = "center")
                r2_q4_c1, r2_q4_c2 = st.columns(2, vertical_alignment = "center")
                r3_q4_c1, r3_q4_c2 = st.columns(2, vertical_alignment = "center")

                with r1_q4_c1:
                    st.text_input("Downslope Force (Drakensberg Escarpment)",
                                  key = "q4_dra_down")

                with r2_q4_c1:
                    st.text_input("Downslope Force (Chapman's Peak)",
                                  key = "q4_cha_down")

                with r3_q4_c1:
                    st.pills("Answer",
                             ["Drakensberg Escarpment","Chapman's Peak"],
                             key = "q4_ans")

                with r1_q4_c2:
                    st.pills("Units",
                             ["N", "kN", "None"],
                             key = "q4_dra_unt")

                with r2_q4_c2:
                    st.pills("Units",
                             ["N", "kN", "None"],
                             key = "q4_cha_unt")

                with r3_q4_c2:
                    st.pills("Motivation",
                             ["Full Credit", "Partial Credit", "No Credit"],
                             key = "q4_mot")

                st.divider()

                st.markdown("**Question 5**")

                r1_q5_c1, r1_q5_c2 = st.columns(2, vertical_alignment = "center")
                r2_q5_c1, r2_q5_c2 = st.columns(2, vertical_alignment = "center")

                with r1_q5_c1:
                    st.text_input("Barchan migration rate",
                                  key = "q5_mr_val")
                with r2_q5_c1:
                    st.text_input("Answer",
                                  key = "q5_md_val")

                with r1_q5_c2:
                    st.pills("Units",
                             ["m/year", "None"],
                             key = "q5_mr_unt")

                with r2_q5_c2:
                    st.pills("Units",
                             ["m", "None"],
                             key = "q5_md_unt")

                st.pills("Motivation",
                         ["Full Credit", "Partial Credit", "No Credit"],
                         key = "q5_mot")

                st.divider()

                st.markdown("**Question 6**")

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
                            st.download_button(label = "Download",
                                               data = st.session_state["graded_submission"],
                                               file_name = st.session_state["graded_filename"],
                                               mime = "image/png",
                                               on_click = lambda: st.session_state.update({"download_complete" : True}),
                                               key = "download_btn")

                            if st.session_state["script_index"] < len(uploaded_files) - 1 and st.session_state["download_complete"]:
                                with fin_c3:
                                    st.button("Next Submission",
                                              on_click = next_submission,
                                              key = "next_btn")

    with tab_2:
        questions, memo = load_solution()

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
