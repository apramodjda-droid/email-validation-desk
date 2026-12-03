import io
import smtplib
import time
import dns.resolver
import pandas as pd
import streamlit as st
from email_validator import validate_email, EmailNotValidError

st.set_page_config(page_title="Email Validation Desk", page_icon="✉️", layout="wide")
st.title("Email Validation Desk")
st.caption("API-free syntax and DNS verification • No messages are sent")
st.info("Domain verification does not confirm that an individual mailbox exists. SMTP verification is not enabled on this cloud version.")

def check(raw, cache):
    raw = str(raw).strip()
    try:
        email = validate_email(raw, check_deliverability=False).normalized
    except EmailNotValidError as exc:
        return {"Normalized email": raw, "Status": "Invalid", "Reason": str(exc)}
    domain = email.rsplit("@", 1)[1]
    if domain not in cache:
        resolver = dns.resolver.Resolver()
        resolver.lifetime = 4
        try:
            mx = resolver.resolve(domain, "MX")
            cache[domain] = ("Invalid", "Null MX: domain does not accept mail") if all(str(x.exchange) == "." for x in mx) else ("Domain verified", "MX found; mailbox unconfirmed")
        except dns.resolver.NXDOMAIN:
            cache[domain] = ("Invalid", "Domain does not exist")
        except dns.resolver.NoAnswer:
            cache[domain] = ("Unknown", "No MX; implicit mail routing may be possible")
        except Exception:
            cache[domain] = ("Unknown", "DNS lookup unavailable or timed out")
    status, reason = cache[domain]
    if status == "Domain verified" and domain in {"mailinator.com", "guerrillamail.com", "10minutemail.com", "yopmail.com"}:
        status, reason = "Risky", "Known disposable provider"
    return {"Normalized email": email, "Status": status, "Reason": reason}

single, bulk, connectivity = st.tabs(["Single email", "Bulk verification", "SMTP connectivity test"])
with single:
    email = st.text_input("Email address")
    if st.button("Verify email", type="primary"):
        st.json(check(email, {}))
with bulk:
    upload = st.file_uploader("Upload your database", type=["csv", "xlsx", "xls"])
    if upload is not None:
        try:
            df = pd.read_csv(upload, dtype=str, keep_default_na=False) if upload.name.lower().endswith(".csv") else pd.read_excel(upload, dtype=str, keep_default_na=False)
        except Exception as exc:
            st.error(f"Unable to read file: {exc}")
            st.stop()
        if len(df.columns) == 0 or len(df) == 0:
            st.warning("The file is empty.")
            st.stop()
        cols = list(df.columns)
        default = next((i for i,c in enumerate(cols) if "email" in str(c).lower()), 0)
        col = st.selectbox("Email column", cols, index=default)
        dedup = st.checkbox("Remove duplicate email addresses", value=True)
        st.caption("Maximum 5,000 rows per run. DNS results are reused within each run.")
        if st.button("Validate database", type="primary"):
            if len(df) > 5000:
                st.error("Please split the file into batches of 5,000 rows or fewer.")
            else:
                data = df.copy()
                if dedup:
                    data = data.loc[~data[col].astype(str).str.strip().str.casefold().duplicated()].copy()
                data = data.reset_index(drop=True)
                cache, results = {}, []
                progress = st.progress(0)
                for i, value in enumerate(data[col]):
                    results.append(check(value, cache))
                    progress.progress((i+1)/len(data))
                report = pd.DataFrame(results).add_prefix("Validation - ")
                for c in report.columns:
                    while c in data.columns:
                        c_new = c + " (new)"
                        report = report.rename(columns={c:c_new})
                        c = c_new
                st.session_state["report"] = pd.concat([data, report], axis=1)
                st.session_state["status_col"] = report.columns[1]
        if "report" in st.session_state:
            report = st.session_state["report"]
            status_col = st.session_state["status_col"]
            st.subheader("Validation results")
            metrics = st.columns(4)
            for widget, status in zip(metrics, ["Domain verified", "Invalid", "Risky", "Unknown"]):
                widget.metric(status, int((report[status_col] == status).sum()))
            selected = st.multiselect("Filter results", list(report[status_col].unique()), default=list(report[status_col].unique()))
            filtered = report[report[status_col].isin(selected)]
            st.dataframe(filtered, use_container_width=True)
            safe = filtered.copy()
            for c in safe.columns:
                safe[c] = safe[c].map(lambda v: "'" + v if isinstance(v,str) and v.lstrip().startswith(("=", "+", "-", "@")) else v)
            st.download_button("Download CSV", safe.to_csv(index=False).encode("utf-8-sig"), "validation.csv", "text/csv")
            buffer = io.BytesIO()
            safe.to_excel(buffer, index=False, engine="openpyxl")
            st.download_button("Download Excel", buffer.getvalue(), "validation.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            if st.button("Clear results"):
                st.session_state.pop("report", None)
                st.session_state.pop("status_col", None)
                st.rerun()

with connectivity:
    st.subheader("Outbound SMTP connectivity")
    st.caption("Tests TCP port 25 and the SMTP greeting on fixed public mail servers. No email address, credentials, or message is transmitted.")
    if st.button("Run SMTP connectivity test", type="primary"):
        rows = []
        with st.spinner("Checking outbound SMTP access..."):
            for host in ["gmail-smtp-in.l.google.com", "alt1.gmail-smtp-in.l.google.com", "mta5.am0.yahoodns.net"]:
                start = time.monotonic()
                client = smtplib.SMTP(timeout=5)
                try:
                    code, greeting = client.connect(host, 25)
                    status = "Reachable" if code == 220 else "Connected; unexpected greeting"
                    detail = "SMTP response " + str(code)
                except (TimeoutError, OSError, smtplib.SMTPException) as exc:
                    status = "Not confirmed"
                    detail = str(exc)[:250]
                finally:
                    client.close()
                rows.append({"Server": host, "Port": 25, "Status": status, "Detail": detail, "Seconds": round(time.monotonic()-start, 2)})
        st.session_state["smtp_connectivity"] = rows
    if "smtp_connectivity" in st.session_state:
        rows = st.session_state["smtp_connectivity"]
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        if any(row["Status"] == "Reachable" for row in rows):
            st.success("At least one SMTP server returned a greeting. Outbound SMTP is reachable for that destination.")
        else:
            st.warning("SMTP access could not be confirmed. Hosting restrictions, DNS, or remote server filtering may be responsible.")
        st.info("Connectivity alone does not establish whether a mailbox exists. Recipient verification is not performed by this test.")
