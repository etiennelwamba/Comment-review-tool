# Deploy Comment Reviewer to Streamlit Community Cloud

## Add the files to GitHub

In your existing `comment-reviewer` repository, use **Add file → Upload files**. Add `streamlit_app.py`, `requirements.txt`, and this guide to the repository root on `main`. The Streamlit app also imports the two existing Python modules below. Make sure GitHub shows the same paths.

```text
streamlit_app.py
requirements.txt
STREAMLIT_DEPLOYMENT.md
comment_reviewer/
  ai.py
  office.py
```

`Reviewer.py` remains the entry point for the local browser app. Keep API keys, source documents, and generated reports out of the repository.

## Create the hosted app

1. Sign in to Streamlit Community Cloud and connect your GitHub account. Give Streamlit access to your `comment-reviewer` repository. [Open your Streamlit workspace](https://share.streamlit.io/)
2. Choose **Create app**, then **Yup, I have an app**. Set **Repository** to `YOUR-GITHUB-USERNAME/comment-reviewer`, **Branch** to `main`, and **Main file path** to `streamlit_app.py`.
3. In **Advanced settings**, select **Python 3.13**. Leave **Secrets** empty. Each visitor enters their own OpenAI or Claude API key in the app.
4. Choose an optional subdomain and click **Deploy**. When the app loads, use **Share → Copy link** to get the `streamlit.app` URL. [Streamlit deployment guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)
5. If you deploy from a private GitHub repository, the app starts private. Invite specific people from **Share**, or set the app to public under **App settings → Sharing** to make the link usable by anyone. [Streamlit sharing guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/share-your-app)

## Verify the hosted version

Open the hosted URL, upload sample `.docx` and `.xlsx` files, and choose a provider. Enter your API key, load or type a model ID, and click **Process comments**. Validate every comment using **Respond**, **Skip**, or **Insert**, then choose **Yes, generate report** and download the Word file. Check that it contains the topic summaries and decision log.

The hosted app accepts up to 30 MB total per review. Files are uploaded to the hosted app, and relevant extracted text and decisions are sent to the selected AI provider. Each visitor’s work is kept in their active session. Download your report before refreshing or closing the tab.

## Run the Streamlit version locally

From the repository folder with Python 3.13 selected, run these commands.

```powershell
python -m pip install -r requirements.txt
python -m streamlit run streamlit_app.py
```

If deployment reports `ModuleNotFoundError: comment_reviewer`, check the module paths in GitHub against the file list above. If the app opens but model loading or grouping fails, use the provider error shown in the app to check the key, model, and account access.
