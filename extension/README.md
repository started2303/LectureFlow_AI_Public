# LectureFlow AI for Chrome

LectureFlow AI adds a Chrome side panel for sending lecture sources to the existing local LectureFlow AI server and opening the resulting transcript, notes and presentation. Requires Chrome 116 or later and a working LectureFlow AI backend.

## Install from source

1. From `C:\Projects\LectureFlow_AI`, run the existing launcher or start the backend in PowerShell.

   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
   ```

   Use the running server if one is already listening on port 8000. Follow the main project README to set up local models.
2. Open `chrome://extensions`, enable **Developer mode**, select **Load unpacked**, then choose the folder that contains `manifest.json`. If updating an existing installation, replace the extension files in the already loaded folder, then click **Reload** on its card. The manifest keeps the same public key and ID for compatibility with the existing backend.
3. Open an accessible lecture and click **LectureFlow AI** in Chrome's toolbar. Select the video source if several appear, then click **Конспект пен презентация жасау**.

If Chrome withholds the current page address, click **Разрешить доступ к этому сайту**, paste the open page's address and click **Запросить разрешение**. Chrome asks you to approve access to that site. This works without granting access to all sites or to browser history. A video or subtitle file on a different origin can require its own permission.

## Lecture sources

- A published page transcript with WebVTT or SRT timing is preferred, followed by a permitted VTT or SRT subtitle track. The server retains the original text and uses its timestamps without running speech recognition. A standalone untimed transcript is detected but requires timed text or a supported media source before it can be processed.
- When the site explicitly offers a supported MP4 or WebM download, the extension can send the permitted video to the local server. Wikimedia Commons also supports original files with an eligible public-domain or open license. If both captions and a downloadable video are available, the panel offers a separate video button.
- Where supported, tab audio can be recorded with your consent. Click the toolbar icon on the lesson tab before selecting **Начать запись вкладки**. Start the video from the beginning, then choose **Завершить запись и обработать** at the end. Recording runs in real time and follows the server's duration and size limits. Audio remains audible during recording.
- Grant site access in the panel if you want to retain it for that site or Chrome prompts for the source. Cross-origin resources and downloads still follow the backend's validation rules. Protected media and YouTube acquisition are blocked. Stepik detection uses your existing access to the open lesson.

The panel shows the current lesson and its processing stage. The transcript, notes, slides and download buttons appear as the corresponding results become available. Previous jobs are available in the main LectureFlow workspace. If an upload fails, the panel offers a retry with the retained media.

The extension accepts video and recordings starting at one minute by default. The ordinary web upload keeps its own duration setting. If processing failed after the server stored the video, **Повторить обработку** uses the same job and file. It resumes from a saved transcript when one exists and continues automatically through notes and presentation.

## Verification

The main repository's `docs/VERIFICATION.md` records the coverage and limits of the browser and inference tests. Run the local DOM checks with `node --test scripts/test_extension.cjs scripts/test_extension_v2_unit.cjs`.

With the project's Playwright/Chrome test dependencies and owned fixture in place, run `.\.venv\Scripts\python.exe scripts/verify_extension.py --v2` when port 8000 is free. The five-site test uses a new isolated job database and requires proof of fresh media submissions for the local fixture and Wikimedia Commons. It writes the browser and backend evidence under `.runtime/extension-v2/` and holds inference.
