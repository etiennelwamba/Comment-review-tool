# Comment Reviewer

Comment Reviewer brings feedback from multiple Word documents and Excel workbooks into one review queue. Choose OpenAI or Claude to group comments by topic, review them one at a time, and download a Word report with a topic summary and a full decision log.

## Review comments

1. Upload one or more `.docx` or `.xlsx` files. The app can read Word comments, Excel notes and threaded comments, and feedback written in paragraphs, tables, or cells.
2. Choose **OpenAI** or **Claude** under **AI settings**. Enter your API key, then click **Load models** to choose a model or enter its ID directly.
3. Click **Process comments**. The app groups the comments by topic and shows the source file and location for each one.
4. For each comment, choose **Respond**, **Skip**, or **Insert**. Add a reply, an optional skip note, or a proposed edit, then click **Validate and continue**. **Insert** saves the proposed edit for the report.
5. After the last comment, choose whether to generate and download `comment-review-report.docx`.

Choose **Include every text entry** to review short or unlabeled feedback, or **Use built-in comments and comment columns** to focus on explicitly marked feedback.

## Run locally

Use Python 3.13. From the repository folder, run the original browser app. It uses Python’s standard library and opens in your default browser.

```sh
python Reviewer.py
```

To run the Streamlit version locally, install its dependencies and start it from the same folder.

```sh
python -m pip install -r requirements.txt
python -m streamlit run streamlit_app.py
```

## Deploy to Streamlit Community Cloud

Connect this GitHub repository to Streamlit Community Cloud and set the main file path to `streamlit_app.py`. After deployment, copy the `streamlit.app` link from the **Share** menu and choose who can access it. [Deployment and sharing instructions](STREAMLIT_DEPLOYMENT.md)

## API keys and documents

Each reviewer supplies their own API key in the app. Both versions send relevant extracted text to the selected provider for analysis and send review decisions when generating a report. The hosted version also receives the uploaded files on its Streamlit server and accepts up to 30 MB total per review.

Keep API keys and review files out of GitHub. Review progress is tied to the active browser session, so download your report before refreshing or closing the tab.
