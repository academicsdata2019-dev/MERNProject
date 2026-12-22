import os, hashlib, hmac, secrets, re
import streamlit as st
import pandas as pd
import pdfplumber
import psycopg
from psycopg.rows import dict_row

st.set_page_config(page_title="SPMS | Student Project Management", page_icon="🎓", layout="wide")

def cfg(k, default=""):
    try:
        return st.secrets.get(k, os.getenv(k, default))
    except Exception:
        return os.getenv(k, default)

def db():
    url = cfg("DATABASE_URL")
    if not url:
        raise RuntimeError("Set DATABASE_URL in Streamlit Secrets.")
    return psycopg.connect(url, row_factory=dict_row, connect_timeout=15)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(user_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, full_name TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('ADMIN','FACULTY','STUDENT')), is_active BOOLEAN DEFAULT TRUE, created_at TIMESTAMPTZ DEFAULT NOW());
CREATE TABLE IF NOT EXISTS students(student_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, roll_no TEXT UNIQUE NOT NULL, student_name TEXT NOT NULL, email TEXT, phone TEXT, academic_year TEXT NOT NULL, user_id BIGINT UNIQUE REFERENCES users(user_id), is_active BOOLEAN DEFAULT TRUE);
CREATE TABLE IF NOT EXISTS faculty(faculty_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, faculty_name TEXT NOT NULL, employee_code TEXT UNIQUE, email TEXT, user_id BIGINT UNIQUE REFERENCES users(user_id));
CREATE TABLE IF NOT EXISTS project_groups(group_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, group_number TEXT NOT NULL, academic_year TEXT NOT NULL, max_members INT NOT NULL DEFAULT 2, status TEXT DEFAULT 'ACTIVE', created_at TIMESTAMPTZ DEFAULT NOW(), UNIQUE(group_number,academic_year));
CREATE TABLE IF NOT EXISTS group_members(membership_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, group_id BIGINT REFERENCES project_groups(group_id), student_id BIGINT REFERENCES students(student_id), member_role TEXT DEFAULT 'MEMBER', joined_at TIMESTAMPTZ DEFAULT NOW(), left_at TIMESTAMPTZ);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_group_per_student ON group_members(student_id) WHERE left_at IS NULL;
CREATE TABLE IF NOT EXISTS group_requests(request_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, group_id BIGINT REFERENCES project_groups(group_id), requested_by BIGINT REFERENCES students(student_id), requested_student BIGINT REFERENCES students(student_id), request_type TEXT NOT NULL, reason TEXT NOT NULL, status TEXT DEFAULT 'PENDING', decided_by BIGINT REFERENCES users(user_id), decision_remarks TEXT, created_at TIMESTAMPTZ DEFAULT NOW(), decided_at TIMESTAMPTZ);
CREATE TABLE IF NOT EXISTS projects(project_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, group_id BIGINT UNIQUE REFERENCES project_groups(group_id), title TEXT NOT NULL, definition TEXT NOT NULL, problem_statement TEXT, objectives TEXT, technology_stack TEXT, submitted_by BIGINT REFERENCES students(student_id), status TEXT DEFAULT 'SUBMITTED', submitted_at TIMESTAMPTZ DEFAULT NOW(), updated_at TIMESTAMPTZ DEFAULT NOW());
CREATE TABLE IF NOT EXISTS project_versions(version_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, project_id BIGINT REFERENCES projects(project_id), version_no INT NOT NULL, title TEXT NOT NULL, definition TEXT NOT NULL, submitted_at TIMESTAMPTZ DEFAULT NOW(), UNIQUE(project_id,version_no));
CREATE TABLE IF NOT EXISTS milestones(milestone_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, group_id BIGINT REFERENCES project_groups(group_id), milestone_name TEXT NOT NULL, weight NUMERIC(5,2) NOT NULL, completion INT DEFAULT 0, status TEXT DEFAULT 'PENDING', remarks TEXT, updated_at TIMESTAMPTZ DEFAULT NOW(), UNIQUE(group_id,milestone_name));
CREATE TABLE IF NOT EXISTS review_requests(request_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, group_id BIGINT REFERENCES project_groups(group_id), requested_by BIGINT REFERENCES students(student_id), review_type TEXT NOT NULL, purpose TEXT NOT NULL, reason TEXT NOT NULL, modifications TEXT, status TEXT DEFAULT 'PENDING', decision_remarks TEXT, requested_at TIMESTAMPTZ DEFAULT NOW());
CREATE TABLE IF NOT EXISTS review_logs(log_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, request_id BIGINT UNIQUE REFERENCES review_requests(request_id), group_id BIGINT REFERENCES project_groups(group_id), faculty_id BIGINT REFERENCES faculty(faculty_id), review_date TIMESTAMPTZ DEFAULT NOW(), outcome TEXT, remarks TEXT NOT NULL, next_action TEXT, attendees TEXT);
CREATE TABLE IF NOT EXISTS progress_history(progress_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, group_id BIGINT REFERENCES project_groups(group_id), calculated NUMERIC(5,2), override NUMERIC(5,2), effective NUMERIC(5,2), reason TEXT, updated_by BIGINT REFERENCES users(user_id), created_at TIMESTAMPTZ DEFAULT NOW());
CREATE TABLE IF NOT EXISTS audit_logs(audit_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY, actor BIGINT REFERENCES users(user_id), action TEXT, details JSONB DEFAULT '{}'::jsonb, created_at TIMESTAMPTZ DEFAULT NOW());
"""

def pw_hash(p):
    salt = secrets.token_bytes(16)
    key = hashlib.pbkdf2_hmac("sha256", p.encode(), salt, 250000)
    return salt.hex()+":"+key.hex()

def pw_ok(p, stored):
    try:
        salt, key = stored.split(":")
        return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256",p.encode(),bytes.fromhex(salt),250000).hex(),key)
    except Exception:
        return False

def init():
    with db() as c:
        for q in SCHEMA.split(";"):
            if q.strip(): c.execute(q)
        u = cfg("BOOTSTRAP_ADMIN_USERNAME","admin")
        p = cfg("BOOTSTRAP_ADMIN_PASSWORD")
        if p and not c.execute("SELECT 1 FROM users WHERE username=%s",(u,)).fetchone():
            c.execute("INSERT INTO users(username,password_hash,full_name,role) VALUES(%s,%s,%s,'ADMIN')",(u,pw_hash(p),cfg("BOOTSTRAP_ADMIN_NAME","System Administrator")))

def one(q,args=()):
    with db() as c: return c.execute(q,args).fetchone()

def many(q,args=()):
    with db() as c: return c.execute(q,args).fetchall()

def login(u,p):
    x=one("SELECT * FROM users WHERE username=%s AND is_active",(u.strip(),))
    if x and pw_ok(p,x["password_hash"]):
        st.session_state.user=dict(x); st.rerun()
    st.error("Invalid username or password.")

def active_group(sid):
    return one("SELECT g.* FROM group_members m JOIN project_groups g USING(group_id) WHERE m.student_id=%s AND m.left_at IS NULL",(sid,))

def members(gid):
    return many("SELECT s.student_id,s.roll_no,s.student_name,m.member_role FROM group_members m JOIN students s USING(student_id) WHERE m.group_id=%s AND m.left_at IS NULL ORDER BY m.joined_at",(gid,))

def create_group(ids,year):
    with db() as c:
        c.execute("LOCK TABLE project_groups IN SHARE ROW EXCLUSIVE MODE")
        for sid in ids:
            s=c.execute("SELECT * FROM students WHERE student_id=%s AND is_active FOR UPDATE",(sid,)).fetchone()
            if not s or s["academic_year"]!=year: raise ValueError("Student is not active in the selected academic year.")
            if c.execute("SELECT 1 FROM group_members WHERE student_id=%s AND left_at IS NULL",(sid,)).fetchone(): raise ValueError("One selected student is already assigned to a group.")
        n=c.execute("SELECT COALESCE(MAX(SUBSTRING(group_number FROM '[0-9]+$')::int),0)+1 n FROM project_groups WHERE academic_year=%s",(year,)).fetchone()["n"]
        no=f"GRP-{n:03d}"
        gid=c.execute("INSERT INTO project_groups(group_number,academic_year) VALUES(%s,%s) RETURNING group_id",(no,year)).fetchone()["group_id"]
        for i,sid in enumerate(ids): c.execute("INSERT INTO group_members(group_id,student_id,member_role) VALUES(%s,%s,%s)",(gid,sid,"LEADER" if i==0 else "MEMBER"))
        for name,w in [("Requirement Analysis",10),("System Design",15),("Database Design",15),("Implementation",30),("Testing",15),("Documentation",10),("Final Demonstration",5)]:
            c.execute("INSERT INTO milestones(group_id,milestone_name,weight) VALUES(%s,%s,%s)",(gid,name,w))
        return no,gid

def student_portal(user):
    s=one("SELECT * FROM students WHERE user_id=%s",(user["user_id"],))
    if not s: st.error("Student profile is not linked. Contact administrator."); return
    g=active_group(s["student_id"])
    page=st.sidebar.radio("Student Menu",["Dashboard","Group Registration","Project Definition","Faculty Review & Log"])
    if page=="Group Registration":
        st.title("Project Group Registration")
        if g:
            st.success(f"You are registered in {g['group_number']}.")
            st.dataframe(pd.DataFrame(members(g["group_id"])),use_container_width=True,hide_index=True)
            st.subheader("Request an additional member")
            q=st.text_input("Search student by roll number or name")
            hits=many("SELECT student_id,roll_no,student_name FROM students WHERE is_active AND (LOWER(roll_no)=LOWER(%s) OR LOWER(student_name) LIKE LOWER(%s)) LIMIT 20",(q,f"%{q}%")) if q else []
            opts={f"{x['roll_no']} — {x['student_name']}":x["student_id"] for x in hits}
            if opts:
                pick=st.selectbox("Student",list(opts)); reason=st.text_area("Reason for exceeding two members")
                if st.button("Request faculty approval"):
                    with db() as c: c.execute("INSERT INTO group_requests(group_id,requested_by,requested_student,request_type,reason) VALUES(%s,%s,%s,'ADD_MEMBER',%s)",(g["group_id"],s["student_id"],opts[pick],reason))
                    st.success("Request submitted for faculty approval.")
        else:
            st.write("Search your partner. Leave partner empty to request an individual project, which requires faculty approval.")
            partner_roll=st.text_input("Partner Roll No",placeholder="Enter partner roll number")
            partner=None
            if partner_roll.strip():
                partner=one("SELECT student_id,roll_no,student_name FROM students WHERE is_active AND roll_no=%s AND academic_year=%s LIMIT 1",(partner_roll.strip(),s["academic_year"]))
            st.text_input("Partner Name",value=partner["student_name"] if partner else "",disabled=True,placeholder="Student name will appear automatically")
            if partner_roll.strip() and not partner:
                st.warning("No active student found for this roll number in the selected academic year.")
            if partner and partner["student_id"]==s["student_id"]:
                st.error("You cannot register yourself as your own partner.")
            reason=st.text_area("Reason for individual project (if applicable)")
            if st.button("Register group",type="primary"):
                try:
                    if partner_roll.strip() and not partner:
                        st.error("Enter a valid partner roll number before registering.")
                    elif partner and partner["student_id"]==s["student_id"]:
                        st.error("You cannot register yourself as your own partner.")
                    else:
                        ids=[s["student_id"]]+([partner["student_id"]] if partner else [])
                        no,gid=create_group(ids,s["academic_year"])
                        if len(ids)==1:
                            with db() as c: c.execute("INSERT INTO group_requests(group_id,requested_by,request_type,reason) VALUES(%s,%s,'INDIVIDUAL_PROJECT',%s)",(gid,s["student_id"],reason or "Individual project permission requested"))
                            st.warning(f"{no} created provisionally; faculty approval is required.")
                        else: st.success(f"{no} registered.")
                        st.rerun()
                except Exception as e: st.error(str(e))
    elif page=="Project Definition":
        st.title("Project Definition")
        if not g: st.warning("Register a group first."); return
        req=one("SELECT status FROM group_requests WHERE group_id=%s AND request_type='INDIVIDUAL_PROJECT' ORDER BY created_at DESC LIMIT 1",(g["group_id"],))
        if req and req["status"]!="APPROVED": st.warning("Individual project permission is pending or rejected."); return
        p=one("SELECT * FROM projects WHERE group_id=%s",(g["group_id"],))
        with st.form("project"):
            title=st.text_input("Project title",p["title"] if p else "")
            definition=st.text_area("Project definition / abstract",p["definition"] if p else "",height=140)
            problem=st.text_area("Problem statement",p["problem_statement"] if p else "")
            objectives=st.text_area("Objectives",p["objectives"] if p else "")
            stack=st.text_input("Technology stack",p["technology_stack"] if p else "")
            st.caption("One member submits the initial definition on behalf of the whole group.")
            send=st.form_submit_button("Submit project definition")
        if send:
            if not title.strip() or not definition.strip(): st.error("Title and definition are required.")
            else:
                with db() as c:
                    if p:
                        v=c.execute("SELECT COALESCE(MAX(version_no),0)+1 n FROM project_versions WHERE project_id=%s",(p["project_id"],)).fetchone()["n"]
                        c.execute("INSERT INTO project_versions(project_id,version_no,title,definition) VALUES(%s,%s,%s,%s)",(p["project_id"],v,p["title"],p["definition"]))
                        c.execute("UPDATE projects SET title=%s,definition=%s,problem_statement=%s,objectives=%s,technology_stack=%s,submitted_by=%s,status='SUBMITTED',updated_at=NOW() WHERE project_id=%s",(title,definition,problem,objectives,stack,s["student_id"],p["project_id"]))
                    else: c.execute("INSERT INTO projects(group_id,title,definition,problem_statement,objectives,technology_stack,submitted_by) VALUES(%s,%s,%s,%s,%s,%s,%s)",(g["group_id"],title,definition,problem,objectives,stack,s["student_id"]))
                st.success("Project definition submitted."); st.rerun()
    elif page=="Faculty Review & Log":
        st.title("Faculty Review Requests & Log Sheet")
        if not g: st.warning("Register a group first."); return
        with st.form("review"):
            typ=st.radio("Review type",["GROUP","INDIVIDUAL"],horizontal=True)
            purpose=st.selectbox("Purpose",["Project Progress Review","Technical Discussion","Database / Coding Issue","Modification Discussion","Documentation Review","Testing Review","Other"])
            reason=st.text_area("Why are you approaching faculty?")
            mods=st.text_area("Modifications / questions to discuss")
            send=st.form_submit_button("Submit review request")
        if send and reason.strip():
            with db() as c: c.execute("INSERT INTO review_requests(group_id,requested_by,review_type,purpose,reason,modifications) VALUES(%s,%s,%s,%s,%s,%s)",(g["group_id"],s["student_id"],typ,purpose,reason,mods))
            st.success("Request submitted.")
        st.subheader("Request history")
        st.dataframe(pd.DataFrame(many("SELECT purpose,review_type,reason,status,decision_remarks,requested_at FROM review_requests WHERE group_id=%s ORDER BY requested_at DESC",(g["group_id"],))),use_container_width=True,hide_index=True)
        st.subheader("Completed faculty visits")
        st.dataframe(pd.DataFrame(many("SELECT l.review_date,r.purpose,l.outcome,l.remarks,l.next_action,l.attendees FROM review_logs l JOIN review_requests r USING(request_id) WHERE l.group_id=%s ORDER BY l.review_date DESC",(g["group_id"],))),use_container_width=True,hide_index=True)
    else:
        st.title("Student Dashboard")
        if not g: st.info("You have not registered a project group yet."); return
        p=one("SELECT * FROM projects WHERE group_id=%s",(g["group_id"],))
        m=many("SELECT * FROM milestones WHERE group_id=%s ORDER BY milestone_id",(g["group_id"],))
        h=one("SELECT effective FROM progress_history WHERE group_id=%s ORDER BY created_at DESC LIMIT 1",(g["group_id"],))
        pct=float(h["effective"]) if h else (sum(float(x["weight"])*x["completion"] for x in m)/sum(float(x["weight"]) for x in m) if m else 0)
        a,b,c=st.columns(3); a.metric("Group",g["group_number"]); b.metric("Project",p["status"] if p else "Not submitted"); c.metric("Progress",f"{pct:.0f}%")
        st.progress(max(0,min(1,pct/100)))
        st.subheader("Members"); st.dataframe(pd.DataFrame(members(g["group_id"])),use_container_width=True,hide_index=True)
        if p: st.subheader(p["title"]); st.write(p["definition"])
        st.subheader("Milestones"); st.dataframe(pd.DataFrame(m),use_container_width=True,hide_index=True)
        st.subheader("Faculty remarks & review history")
        st.dataframe(pd.DataFrame(many("SELECT r.purpose,l.review_date,l.outcome,l.remarks,l.next_action FROM review_logs l JOIN review_requests r USING(request_id) WHERE l.group_id=%s ORDER BY l.review_date DESC",(g["group_id"],))),use_container_width=True,hide_index=True)

def faculty_portal(user):
    page=st.sidebar.radio("Faculty Menu",["Dashboard","Group Approvals","Review Requests & Log","Project Progress"])
    if page=="Dashboard":
        st.title("Faculty Dashboard")
        for label,q in [("Groups","SELECT COUNT(*) n FROM project_groups WHERE status='ACTIVE'"),("Pending reviews","SELECT COUNT(*) n FROM review_requests WHERE status='PENDING'"),("Pending group permissions","SELECT COUNT(*) n FROM group_requests WHERE status='PENDING'")]:
            pass
        a,b,c=st.columns(3); a.metric("Groups",one("SELECT COUNT(*) n FROM project_groups WHERE status='ACTIVE'")["n"]); b.metric("Pending reviews",one("SELECT COUNT(*) n FROM review_requests WHERE status='PENDING'")["n"]); c.metric("Pending approvals",one("SELECT COUNT(*) n FROM group_requests WHERE status='PENDING'")["n"])
        st.dataframe(pd.DataFrame(many("SELECT g.group_number,g.academic_year,p.title,COALESCE((SELECT effective FROM progress_history h WHERE h.group_id=g.group_id ORDER BY created_at DESC LIMIT 1),(SELECT SUM(weight*completion)/NULLIF(SUM(weight),0) FROM milestones m WHERE m.group_id=g.group_id),0) progress FROM project_groups g LEFT JOIN projects p ON p.group_id=g.group_id ORDER BY g.created_at DESC")),use_container_width=True,hide_index=True)
    elif page=="Group Approvals":
        st.title("Individual Project & Additional Member Approvals")
        rows=many("SELECT r.*,g.group_number,s.roll_no,s.student_name FROM group_requests r JOIN project_groups g USING(group_id) JOIN students s ON s.student_id=r.requested_by WHERE r.status='PENDING' ORDER BY r.created_at")
        for r in rows:
            with st.expander(f"{r['group_number']} · {r['request_type']} · {r['roll_no']}"):
                st.write(r["reason"])
                if r["requested_student"]: st.write(one("SELECT roll_no,student_name FROM students WHERE student_id=%s",(r["requested_student"],)))
                rem=st.text_area("Faculty remarks",key=f"gr{r['request_id']}")
                x,y=st.columns(2)
                for col,decision in [(x,"APPROVED"),(y,"REJECTED")]:
                    if col.button(decision,key=f"ga{decision}{r['request_id']}"):
                        try:
                            with db() as c:
                                req=c.execute("SELECT * FROM group_requests WHERE request_id=%s FOR UPDATE",(r["request_id"],)).fetchone()
                                if decision=="APPROVED" and req["request_type"]=="INDIVIDUAL_PROJECT": c.execute("UPDATE project_groups SET max_members=1 WHERE group_id=%s",(req["group_id"],))
                                if decision=="APPROVED" and req["request_type"]=="ADD_MEMBER":
                                    if c.execute("SELECT 1 FROM group_members WHERE student_id=%s AND left_at IS NULL",(req["requested_student"],)).fetchone(): raise ValueError("Student is already assigned to a group.")
                                    c.execute("INSERT INTO group_members(group_id,student_id) VALUES(%s,%s)",(req["group_id"],req["requested_student"]))
                                    c.execute("UPDATE project_groups SET max_members=(SELECT COUNT(*) FROM group_members WHERE group_id=%s AND left_at IS NULL) WHERE group_id=%s",(req["group_id"],req["group_id"]))
                                c.execute("UPDATE group_requests SET status=%s,decided_by=%s,decision_remarks=%s,decided_at=NOW() WHERE request_id=%s",(decision,user["user_id"],rem,r["request_id"]))
                            st.success(decision); st.rerun()
                        except Exception as e: st.error(str(e))
    elif page=="Review Requests & Log":
        st.title("Review Request Management")
        rows=many("SELECT r.*,g.group_number,s.roll_no,s.student_name FROM review_requests r JOIN project_groups g USING(group_id) JOIN students s ON s.student_id=r.requested_by WHERE r.status='PENDING' ORDER BY r.requested_at")
        for r in rows:
            with st.expander(f"{r['group_number']} · {r['roll_no']} · {r['purpose']}"):
                st.write(r["reason"]); st.write(r["modifications"])
                rem=st.text_area("Decision remarks",key=f"rr{r['request_id']}")
                x,y=st.columns(2)
                for col,decision in [(x,"APPROVED"),(y,"REJECTED")]:
                    if col.button(decision,key=f"rd{decision}{r['request_id']}"):
                        with db() as c: c.execute("UPDATE review_requests SET status=%s,decision_remarks=%s WHERE request_id=%s",(decision,rem,r["request_id"]))
                        st.rerun()
        approved=many("SELECT r.request_id,r.group_id,r.purpose,g.group_number FROM review_requests r JOIN project_groups g USING(group_id) WHERE r.status='APPROVED' ORDER BY r.requested_at")
        if approved:
            labels={f"{r['group_number']} · #{r['request_id']} · {r['purpose']}":r for r in approved}
            pick=st.selectbox("Approved request to complete",list(labels)); r=labels[pick]
            outcome=st.selectbox("Outcome",["Satisfactory","Modification Required","Further Review Required","Completed"])
            rem=st.text_area("Review remarks"); nxt=st.text_area("Next action / modifications"); attendees=st.text_input("Attendees (roll numbers, comma separated)")
            if st.button("Save completed visit log"):
                f=one("SELECT faculty_id FROM faculty WHERE user_id=%s",(user["user_id"],))
                if not f: st.error("Faculty profile is not configured.")
                elif not rem.strip(): st.error("Enter faculty remarks.")
                else:
                    with db() as c:
                        c.execute("INSERT INTO review_logs(request_id,group_id,faculty_id,outcome,remarks,next_action,attendees) VALUES(%s,%s,%s,%s,%s,%s,%s)",(r["request_id"],r["group_id"],f["faculty_id"],outcome,rem,nxt,attendees))
                        c.execute("UPDATE review_requests SET status='COMPLETED' WHERE request_id=%s",(r["request_id"],))
                    st.success("Completed review stored."); st.rerun()
        st.subheader("Completed visit log")
        st.dataframe(pd.DataFrame(many("SELECT g.group_number,r.purpose,l.review_date,l.outcome,l.remarks,l.attendees FROM review_logs l JOIN project_groups g USING(group_id) JOIN review_requests r USING(request_id) ORDER BY l.review_date DESC")),use_container_width=True,hide_index=True)
    else:
        st.title("Project Progress & Definitions")
        rows=many("SELECT p.*,g.group_number FROM projects p JOIN project_groups g USING(group_id) ORDER BY p.submitted_at DESC")
        if rows:
            opts={f"{r['group_number']} — {r['title']}":r for r in rows}; pick=st.selectbox("Project",list(opts)); p=opts[pick]
            st.write(p["definition"]); status=st.selectbox("Definition status",["SUBMITTED","UNDER_REVIEW","APPROVED","MODIFICATION_REQUIRED","REJECTED"],index=["SUBMITTED","UNDER_REVIEW","APPROVED","MODIFICATION_REQUIRED","REJECTED"].index(p["status"]))
            if st.button("Save definition status"):
                with db() as c: c.execute("UPDATE projects SET status=%s WHERE project_id=%s",(status,p["project_id"]))
                st.rerun()
            ms=many("SELECT * FROM milestones WHERE group_id=%s ORDER BY milestone_id",(p["group_id"],))
            for m in ms:
                with st.expander(f"{m['milestone_name']} · {m['completion']}%"):
                    pct=st.slider("Completion",0,100,m["completion"],key=f"m{m['milestone_id']}")
                    remark=st.text_area("Faculty remarks",m["remarks"] or "",key=f"mr{m['milestone_id']}")
                    use=st.checkbox("Override calculated overall progress",key=f"ov{m['milestone_id']}")
                    override=st.slider("Overall progress override",0,100,50,key=f"ovp{m['milestone_id']}") if use else None
                    why=st.text_input("Override reason",key=f"why{m['milestone_id']}") if use else ""
                    if st.button("Save milestone",key=f"save{m['milestone_id']}"):
                        with db() as c:
                            c.execute("UPDATE milestones SET completion=%s,status=%s,remarks=%s,updated_at=NOW() WHERE milestone_id=%s",(pct,"COMPLETED" if pct==100 else ("IN_PROGRESS" if pct else "PENDING"),remark,m["milestone_id"]))
                            calc=c.execute("SELECT COALESCE(SUM(weight*completion)/NULLIF(SUM(weight),0),0) p FROM milestones WHERE group_id=%s",(p["group_id"],)).fetchone()["p"]
                            eff=override if override is not None else calc
                            c.execute("INSERT INTO progress_history(group_id,calculated,override,effective,reason,updated_by) VALUES(%s,%s,%s,%s,%s,%s)",(p["group_id"],calc,override,eff,why,user["user_id"]))
                        st.success(f"Calculated {calc:.1f}% · effective {eff:.1f}%"); st.rerun()

def admin_portal(user):
    st.title("Administrator Console")
    tabs=st.tabs(["Import Students","Create Faculty","Reset Student Password","Groups"])
    with tabs[0]:
        year=st.text_input("Academic year", "2026-27")
        f=st.file_uploader("Upload student attendance list (PDF) or Excel (.xlsx)",type=["pdf","xlsx"])
        st.caption("PDF attendance-register format and Excel files are supported. Required fields: Roll No and Student Name. Email and Phone are optional.")
        def parse_attendance_pdf(uploaded_pdf):
            records=[]
            with pdfplumber.open(uploaded_pdf) as pdf:
                for page in pdf.pages:
                    words=page.extract_words(x_tolerance=2,y_tolerance=3,keep_blank_chars=False)
                    midpoint=page.width/2
                    for side_words in ([w for w in words if w["x0"] < midpoint], [w for w in words if w["x0"] >= midpoint]):
                        side_words=sorted(side_words,key=lambda w:(w["top"],w["x0"]))
                        lines=[]
                        for word in side_words:
                            if not lines or abs(word["top"]-lines[-1]["top"])>2.5:
                                lines.append({"top":word["top"],"words":[word]})
                            else:
                                lines[-1]["words"].append(word)
                        for line in lines:
                            tokens=[w["text"].strip() for w in sorted(line["words"],key=lambda w:w["x0"])]
                            if len(tokens)<2 or not re.fullmatch(r"\d{1,3}",tokens[0]):
                                continue
                            roll=int(tokens[0])
                            name=" ".join(tokens[1:]).strip()
                            if 1 <= roll <= 200 and re.search(r"[A-Za-z]",name) and len(name)>=3:
                                records.append({"roll_no":str(roll),"student_name":name.title(),"email":None,"phone":None})
            unique={}
            for row in records:
                unique[row["roll_no"]]=row
            return pd.DataFrame(list(unique.values()),columns=["roll_no","student_name","email","phone"])
        if f:
            try:
                if f.name.lower().endswith(".pdf"):
                    df=parse_attendance_pdf(f)
                else:
                    df=pd.read_excel(f)
                    df.columns=[str(x).strip().lower().replace(" ","_") for x in df.columns]
                    aliases={"roll_no":["roll_no","rollno","roll_number","no"],"student_name":["student_name","name"]}
                    for target,choices in aliases.items():
                        if target not in df.columns:
                            match=next((col for col in choices if col in df.columns),None)
                            if match: df=df.rename(columns={match:target})
                if not {"roll_no","student_name"}.issubset(df.columns):
                    st.error("Could not identify Roll No and Student Name. Please check the file format.")
                elif df.empty:
                    st.error("No student records could be extracted. Please check the PDF or Excel file.")
                else:
                    st.success(f"Detected {len(df)} student records.")
                    st.dataframe(df[["roll_no","student_name"]],use_container_width=True,hide_index=True)
                    if st.button("Import / Update students",type="primary"):
                        imported=0
                        with db() as c:
                            for _,r in df.iterrows():
                                if pd.isna(r["roll_no"]) or pd.isna(r["student_name"]): continue
                                email=r.get("email")
                                phone=r.get("phone")
                                c.execute("INSERT INTO students(roll_no,student_name,email,phone,academic_year) VALUES(%s,%s,%s,%s,%s) ON CONFLICT(roll_no) DO UPDATE SET student_name=EXCLUDED.student_name,email=EXCLUDED.email,phone=EXCLUDED.phone,academic_year=EXCLUDED.academic_year,is_active=TRUE",(str(r["roll_no"]).strip(),str(r["student_name"]).strip(),None if email is None or pd.isna(email) else str(email),None if phone is None or pd.isna(phone) else str(phone),year))
                                imported+=1
                        st.success(f"Successfully imported / updated {imported} students for {year}.")
            except Exception as e:
                st.error(f"Unable to read the uploaded file: {e}")
    with tabs[1]:
        with st.form("faculty"):
            name=st.text_input("Faculty name"); code=st.text_input("Employee code"); email=st.text_input("Email"); uname=st.text_input("Username"); pw=st.text_input("Temporary password",type="password"); ok=st.form_submit_button("Create faculty account")
        if ok:
            if not all([name,uname,pw]): st.error("Name, username and password are required.")
            else:
                with db() as c:
                    u=c.execute("INSERT INTO users(username,password_hash,full_name,role) VALUES(%s,%s,%s,'FACULTY') RETURNING user_id",(uname,pw_hash(pw),name)).fetchone()
                    c.execute("INSERT INTO faculty(faculty_name,employee_code,email,user_id) VALUES(%s,%s,%s,%s)",(name,code or None,email or None,u["user_id"]))
                st.success("Faculty account created.")
    with tabs[2]:
        st.subheader("Bulk Password Generator")
        st.caption("Generate student login credentials using: first 4 characters of first name + SLICA@ + Roll No. Example: AsodSLICA@1")
        unlinked=many("SELECT * FROM students WHERE is_active AND user_id IS NULL ORDER BY roll_no::integer")
        if unlinked:
            bulk_rows=[]
            for student in unlinked:
                first_name=(student["student_name"] or "").strip().split()[0]
                roll_number=int(student["roll_no"])
                roll_text=str(roll_number)
                username=f"SLICA-{roll_number:03d}"
                bulk_rows.append({"student_id":student["student_id"],"roll_no":roll_number,"student_name":student["student_name"],"username":username,"temporary_password":first_name[:4]+"SLICA@"+roll_text})
            st.write(f"Students without login accounts: **{len(bulk_rows)}**")
            if st.button("Generate bulk passwords",type="primary",key="generate_bulk_student_passwords"):
                st.session_state["spms_bulk_password_preview"]=pd.DataFrame([{k:v for k,v in row.items() if k!="student_id"} for row in bulk_rows])
            # Refresh preview from current generator rules so stale usernames are not retained.
            st.session_state["spms_bulk_password_preview"]=pd.DataFrame([{k:v for k,v in row.items() if k!="student_id"} for row in bulk_rows])
            if "spms_bulk_password_preview" in st.session_state:
                show_bulk_passwords=st.checkbox("Show / Hide generated passwords",value=False,key="show_bulk_student_passwords")
                display_preview=st.session_state["spms_bulk_password_preview"].copy()
                if not show_bulk_passwords:
                    display_preview["temporary_password"]="••••••••••••"
                st.markdown("""
                <style>
                table.spms-credentials {width:100%; border-collapse:collapse;}
                table.spms-credentials th, table.spms-credentials td {padding:8px 10px; border:1px solid rgba(128,128,128,.25);}
                table.spms-credentials th:first-child, table.spms-credentials td:first-child {text-align:center !important;}
                table.spms-credentials th:not(:first-child), table.spms-credentials td:not(:first-child) {text-align:left;}
                </style>
                """, unsafe_allow_html=True)
                display_preview=display_preview.rename(columns={"roll_no":"Roll No.","student_name":"Student Name","username":"Username","temporary_password":"Temporary Password"})
                st.markdown(display_preview.to_html(index=False,escape=True,classes="spms-credentials"),unsafe_allow_html=True)
                download_preview=st.session_state["spms_bulk_password_preview"].rename(columns={"roll_no":"Roll No.","student_name":"Student Name","username":"Username","temporary_password":"Temporary Password"})
                st.download_button("Download credentials (CSV)",download_preview.to_csv(index=False).encode("utf-8-sig"),"SPMS_Student_Login_Credentials.csv","text/csv",key="download_bulk_student_credentials")
                st.warning("This file contains plain-text temporary passwords. Store it securely and distribute credentials privately.")
                if st.button("Create login accounts for all listed students",key="create_all_bulk_student_logins"):
                    created=0
                    with db() as c:
                        for row in bulk_rows:
                            user=c.execute("INSERT INTO users(username,password_hash,full_name,role) VALUES(%s,%s,%s,'STUDENT') ON CONFLICT(username) DO NOTHING RETURNING user_id",(row["username"],pw_hash(row["temporary_password"]),row["student_name"])).fetchone()
                            if user:
                                c.execute("UPDATE students SET user_id=%s WHERE student_id=%s AND user_id IS NULL",(user["user_id"],row["student_id"]))
                                created+=1
                    st.session_state.pop("spms_bulk_password_preview",None)
                    st.success(f"Created {created} student login accounts.")
                    st.rerun()
        else:
            st.success("All active students already have login accounts.")

        st.divider()
        st.subheader("Reset Existing Student Password")
        st.caption("Select any student who already has a login account and set a new password.")
        linked=many("SELECT s.student_id,s.roll_no,s.student_name,u.user_id,u.username FROM students s JOIN users u ON u.user_id=s.user_id WHERE s.is_active AND u.role='STUDENT' ORDER BY s.roll_no::integer")
        if linked:
            reset_options={f"{x['roll_no']} — {x['student_name']} (Username: {x['username']})":x for x in linked}
            reset_pick=st.selectbox("Select student",list(reset_options),key="reset_student_pick")
            selected=reset_options[reset_pick]
            with st.form("reset_student_password_form"):
                new_password=st.text_input("New password",type="password",key="reset_student_new_password")
                confirm_password=st.text_input("Confirm new password",type="password",key="reset_student_confirm_password")
                reset=st.form_submit_button("Reset student password",type="primary")
            st.warning("The new password takes effect immediately. Share it with the student privately.")
            if reset:
                if len(new_password)<8:
                    st.error("Use a password with at least 8 characters.")
                elif new_password!=confirm_password:
                    st.error("The passwords do not match.")
                else:
                    with db() as c:
                        result=c.execute("UPDATE users SET password_hash=%s WHERE user_id=%s AND role='STUDENT' RETURNING user_id",(pw_hash(new_password),selected["user_id"])).fetchone()
                    if result:
                        st.success(f"Password reset successfully for {selected['student_name']} (Roll No. {selected['roll_no']}).")
                    else:
                        st.error("The student login account could not be found. Refresh and try again.")
        else:
            st.info("No active student login accounts are available to reset.")
    with tabs[3]:
        st.dataframe(pd.DataFrame(many("SELECT g.group_number,g.academic_year,s.roll_no,s.student_name,p.title FROM project_groups g LEFT JOIN group_members m ON m.group_id=g.group_id AND m.left_at IS NULL LEFT JOIN students s USING(student_id) LEFT JOIN projects p ON p.group_id = g.group_id ORDER BY g.created_at DESC")),use_container_width=True,hide_index=True)

try:
    init()
except Exception as e:
    st.error("Could not initialize the database. Check Neon DATABASE_URL and connectivity.")
    st.exception(e)
    st.stop()

if "user" not in st.session_state:
    st.title("🎓 Student Project Management System")
    st.caption("Group Registration · Project Definition · Faculty Reviews · Project Progress")
    with st.form("login"):
        u=st.text_input("Username"); p=st.text_input("Password",type="password"); go=st.form_submit_button("Sign in")
    if go: login(u,p)
    st.info("First run: configure DATABASE_URL, BOOTSTRAP_ADMIN_USERNAME and BOOTSTRAP_ADMIN_PASSWORD in Streamlit Secrets.")
    st.stop()

user=st.session_state.user
with st.sidebar:
    st.title("🎓 SPMS"); st.write(user["full_name"]); st.caption(user["role"])
    if st.button("Sign out"):
        del st.session_state["user"]; st.rerun()
if user["role"]=="ADMIN": admin_portal(user)
elif user["role"]=="FACULTY": faculty_portal(user)
else: student_portal(user)
