"""Comment Reviewer entry point for Streamlit Community Cloud."""

from collections import Counter, defaultdict
from hashlib import sha256

import streamlit as st

from comment_reviewer.ai import PROVIDERS, Provider, ProviderError, group_comments, topic_summary
from comment_reviewer.office import build_report, extract


IMPORT_MODES = {
    "auto": "Detect comments automatically",
    "all": "Include every text entry",
    "marked": "Use built-in comments and comment columns",
}
DECISIONS = {"respond": "Respond", "skip": "Skip", "insert": "Insert"}
UPLOAD_MB = 30
UPLOAD_BYTES = UPLOAD_MB * 1024 * 1024
REVIEW_LIMIT = 10_000
WORD_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def read_uploads(files, progress):
    if not files:
        raise ValueError("Add at least one Word or Excel file.")
    if sum(file.size for file in files) > UPLOAD_BYTES:
        raise ValueError(f"Upload up to {UPLOAD_MB} MB of files per review. Split this batch and retry.")

    previous = st.session_state.get("parsed_uploads", {})
    parsed = {}
    st.session_state.parsed_uploads = parsed
    entries, names = [], set()
    text_bytes = 0
    for index, file in enumerate(files, 1):
        progress.progress((index - 1) / len(files), text=f"Reading file {index} of {len(files)} · {file.name}")
        data = file.getvalue()
        cache_key = (file.name, sha256(data).digest())
        source = file.name
        suffix = 2
        while source in names:
            source = f"{file.name} ({suffix})"
            suffix += 1
        names.add(source)

        try:
            extracted = parsed.get(cache_key, previous.get(cache_key))
            if extracted is None:
                extracted = extract(file.name, data)
        except ValueError as error:
            raise ValueError(f"{file.name} · {error}") from error
        text_bytes += sum(len(item["text"].encode("utf-8")) + len(item["context"].encode("utf-8")) for item in extracted)
        if len(entries) + len(extracted) > REVIEW_LIMIT or text_bytes > UPLOAD_BYTES:
            raise ValueError("These files contain too much text for one review. Split this batch and retry.")
        parsed[cache_key] = extracted
        entries.extend({**item, "file": source} for item in extracted)
        progress.progress(index / len(files), text=f"Read {index} of {len(files)} files")

    if not entries:
        raise ValueError("No comments or readable text were found in these files.")
    return entries, names


def ai_settings():
    kind = st.selectbox("Provider", list(PROVIDERS), format_func=lambda name: PROVIDERS[name][0])
    key = st.text_input("API key", type="password", key=f"api_key_{kind}").strip()
    model_owner = (kind, sha256(key.encode()).digest())
    if st.button("Load models"):
        try:
            with st.spinner("Loading available models…", show_time=True):
                models = Provider({"provider": kind, "key": key}, need_model=False).models()
            st.session_state.available_models = (model_owner, models)
            if not models:
                st.info("This key returned no models. You can enter a model ID directly.")
        except (ValueError, ProviderError) as error:
            st.error(str(error))

    owner, models = st.session_state.get("available_models", (None, []))
    if owner == model_owner and models:
        model_names = {item["id"]: item["name"] for item in models}
        model = st.selectbox(
            "Model", list(model_names), index=None, placeholder="Choose or enter a model ID",
            accept_new_options=True, format_func=lambda name: model_names.get(name, name),
            key=f"loaded_model_{kind}",
        )
    else:
        model = st.text_input("Model ID", key=f"manual_model_{kind}", placeholder="Enter a model ID or load models")
    return {"provider": kind, "key": key, "model": (model or "").strip()}


def show_setup():
    st.header("Start a review")
    st.caption("Bring Word and Excel feedback into one queue, grouped by topic.")
    sources, settings_column = st.columns([3, 2], gap="large")
    with sources:
        st.subheader("Source files")
        files = st.file_uploader(
            "Add Word and Excel files", type=["docx", "xlsx"],
            accept_multiple_files=True, max_upload_size=UPLOAD_MB,
            help=f"You can add multiple files, with up to {UPLOAD_MB} MB total per review.",
        )
        mode = st.selectbox("Comments to import", list(IMPORT_MODES), format_func=IMPORT_MODES.__getitem__)
    with settings_column:
        st.subheader("AI settings")
        settings = ai_settings()
        st.caption("Enter your own provider API key. The hosted app receives your files and uses your key to send "
                   "extracted text and reviewer decisions to the selected provider.")

    if not st.button("Process comments", type="primary"):
        return
    progress = st.progress(0.0, text="Preparing files…")
    try:
        if not files:
            raise ValueError("Add at least one Word or Excel file.")
        provider = Provider(settings)
        entries, source_names = read_uploads(files, progress)
        progress.empty()
        with st.spinner(f"{provider.name} is grouping comments by topic…", show_time=True):
            comments = group_comments(provider, entries, mode)
        if not comments:
            raise ValueError("No comments matched. Choose Include every text entry to review all readable text.")
    except (ValueError, ProviderError) as error:
        st.error(str(error))
        return
    finally:
        progress.empty()

    included = {entry["file"] for entry in comments}
    st.session_state.review = {
        "screen": "review", "comments": comments, "settings": settings, "index": 0,
        "decisions": {}, "drafts": {}, "report": None, "declined": False,
        "omitted_sources": sorted(source_names - included),
    }
    st.session_state.pop("parsed_uploads", None)
    st.session_state.pop("available_models", None)
    st.rerun()


def show_review(review):
    comments, decisions = review["comments"], review["decisions"]
    index = review["index"]
    comment = comments[index]
    identifier = comment["id"]
    st.header("Review comments")
    st.progress(len(decisions) / len(comments), text=f"{len(decisions)} of {len(comments)} reviewed")
    if review["omitted_sources"]:
        st.caption("No comments matched in " + ", ".join(review["omitted_sources"]) + ".")
    with st.container(border=True):
        st.caption(f"Comment {index + 1} of {len(comments)}")
        st.text(comment["topic"])
        st.text(" · ".join(filter(None, (comment["file"], comment["location"], comment["author"], comment["kind"]))))
        st.text(comment["text"])
        if comment["context"]:
            with st.expander("Source context"):
                st.text(comment["context"])

    previous_choice, previous_text = review["drafts"].get(identifier, decisions.get(identifier, (None, "")))
    options = list(DECISIONS)
    with st.form(f"review_{identifier}"):
        choice = st.radio("Your decision", options, index=options.index(previous_choice) if previous_choice else None,
                          format_func=DECISIONS.__getitem__, horizontal=True, key=f"decision_{identifier}")
        response = st.text_area("Response, note, or proposed edit", value=previous_text, max_chars=16_000,
                                help="Insert saves your proposed edit in the report.", key=f"response_{identifier}")
        save = st.form_submit_button("Validate and continue", type="primary")
        previous = st.form_submit_button("Previous", disabled=index == 0)

    if previous:
        review["drafts"][identifier] = (choice, response)
        review["index"] = index - 1
        st.rerun()
    if save:
        if choice is None:
            st.error("Choose Respond, Skip, or Insert.")
            return
        response = response.strip()
        if choice != "skip" and not response:
            st.error("Enter your response." if choice == "respond" else "Enter your proposed edit.")
            return
        new_decision = (choice, response)
        if decisions.get(identifier) != new_decision:
            review["report"] = None
            review["declined"] = False
        decisions[identifier] = new_decision
        review["drafts"].pop(identifier, None)
        pending = [position for position, item in enumerate(comments) if item["id"] not in decisions]
        if pending:
            review["index"] = next((position for position in pending if position > index), pending[0])
        else:
            review["screen"] = "report"
        st.rerun()


def generate_report(review):
    groups = defaultdict(list)
    for item in review["comments"]:
        action, response = review["decisions"][item["id"]]
        groups[item["topic"]].append({**item, "decision": action, "response": response})

    provider = Provider(review["settings"])
    summaries = {}
    progress = st.progress(0.0, text="Preparing the Word report…")
    try:
        with st.spinner(f"{provider.name} is writing topic summaries…", show_time=True):
            for index, (topic, comments) in enumerate(groups.items(), 1):
                progress.progress((index - 1) / len(groups), text=f"Summarizing topic {index} of {len(groups)}")
                summaries[topic] = topic_summary(provider, topic, comments)
            progress.progress(1.0, text="Assembling the Word document…")
            return build_report(groups, summaries)
    finally:
        progress.empty()


def show_completion(review):
    st.header("You have completed your review.")
    totals = Counter(action for action, _ in review["decisions"].values())
    for column, (action, label) in zip(st.columns(3), (
        ("respond", "Responses"), ("skip", "Skipped"), ("insert", "Proposed edits"),
    )):
        column.metric(label, totals[action])

    if review["report"] is None and not review["declined"]:
        st.subheader("Do you want a report?")
        generate = st.button("Yes, generate report", type="primary")
        if st.button("No, finish"):
            review["declined"] = True
            st.rerun()
    else:
        generate = False
    if review["declined"]:
        st.caption("Review finished. You can still generate a report before starting a new review.")
        generate = st.button("Generate report")
    if generate:
        try:
            review["report"] = generate_report(review)
            review["declined"] = False
            st.rerun()
        except (ValueError, ProviderError) as error:
            st.error(str(error))

    if report := review["report"]:
        st.download_button("Download Word report", report, file_name="comment-review-report.docx",
                           mime=WORD_MIME, on_click="ignore", type="primary")
    if st.button("Back to decisions"):
        review["screen"] = "review"
        st.rerun()
    if st.button("Start a new review"):
        del st.session_state.review
        st.rerun()


def main():
    st.set_page_config(page_title="Comment Reviewer", layout="wide")
    st.title("Comment Reviewer")
    review = st.session_state.get("review")
    if review is None:
        show_setup()
    elif review["screen"] == "review":
        show_review(review)
    else:
        show_completion(review)


if __name__ == "__main__":
    main()
