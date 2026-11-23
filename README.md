# HELAL'S English Centre: class clips (cloud, with approval)

Runs on GitHub Actions every hour. No computer needed. Approval happens in Telegram (Approve / Cancel / Re-edit buttons).

1. **Make:** takes the next class video from Drive `HELAL Auto Clips/1_Upload_Videos_Here`. Gemini listens to the audio (Bangla + English), finds every good part and decides:
   - **Short**: 20-60 s highlight, rendered vertical 9:16 with brand title, logo, CTA.
   - **Long**: the complete practice/conversation with one student, landscape 16:9 with logo card, lower-third title and CTA at the end.
   It writes honest overlay titles plus SEO title, description, tags and hashtags. Each video is saved in `2_Clips_For_Approval` and sent to the Telegram bot with **Approve / Cancel / Re-edit** buttons. The class video moves to `5_Processed_Class_Videos`.
2. **Approve:** uploaded to YouTube (Short or normal video) and the Facebook Page (Reel or video); links are sent back in Telegram. **Cancel:** moved to `4_Rejected`. **Re-edit:** the bot asks for feedback in plain Bangla; Gemini turns it into changes (start/end, type, title, description) and the new version is sent again.

State (Telegram offset, clip statuses) lives in Drive `HELAL Auto Clips/bot_state.json`.

Repository secrets (or one JSON secret `APP_SECRETS` holding all of them): `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN` (Drive + YouTube upload, from `tools/get_google_token.py`; enable Drive and YouTube Data APIs and set the OAuth app to "In production"), `GEMINI_API_KEY`, `FB_PAGE_TOKEN` (long-lived user token; pages are in config `facebook_page_ids`), `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.

Settings: `pipeline/config.json`. Prompt and honesty/SEO rules: `pipeline/analyze.py`.
Run by hand: Actions > "Class clips" > Run workflow.
