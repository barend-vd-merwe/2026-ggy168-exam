import streamlit as st

st.set_page_config(page_title="GGY Exam Grader", layout="wide")

with st.sidebar:

    grader = st.text_input("Name of grader", key="graderName")
    pin = st.text_input("Enter PIN number",
                        type = "password",
                        key = "user_pin")
    st.divider()
    
    assessment = st.pills(
        "Which exam is being graded",
        ["Normal Exam", "Supplementary Exam"],
        default = "Normal Exam"
    )
    
    normal_page_1 = st.Page(
        "pages/normal-page-1.py",
        title = "Section A"
    )

    normal_page_2 = st.Page(
        "pages/normal-page-2.py",
        title = "Section A (cont.)"
    )

    normal_page_3 = st.Page(
        "pages/normal-page-3.py",
        title = "Section B"
    )

    if assessment == "Normal Exam":
        pages = [
            st.Page("pages/home-normal-exam.py",title = "Dashboard",default = True),
            st.Page("pages/normal-page-1.py", title = "Page 1"),
            st.Page("pages/normal-page-2.py", title = "Page 2"),
            st.Page("pages/normal-page-3.py", title = "Page 3")
        ]
    elif assessment == "Supplementary Exam":
        pages = [
            st.Page("pages/home-supp-exam.py",title = "Dashboard",default = True),
            st.Page("pages/supp-page-1.py", title = "Page 1"),
            st.Page("pages/supp-page-2.py", title = "Page 2")
        ]

    for page in pages:
        st.page_link(page)


pg = st.navigation(pages, position="hidden")
pg.run()
