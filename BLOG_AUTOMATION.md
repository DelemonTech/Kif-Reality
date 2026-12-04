# Daily blog drafts (Claude)

Every day at 9:00 AM (Dubai time) up to 3 drafts (changeable) are written from your topic list.
Nothing is published automatically: you review and publish each draft yourself.

## 1. API key
In `.env` on each machine (local and server):

    ANTHROPIC_API_KEY=your-key
    PIXABAY_API_KEY=            # optional, gives better stock photos

Restart the server (and Celery on the live server) after changing it. Never commit `.env`.

## 2. Admin
- **Blog automation settings**: on/off, drafts per day, words per article, category, author user,
  "Written By" name and the call-to-action text for new drafts.
- **Blog topics > Add or upload topics**: paste one topic per line (`Topic | points to cover`) or
  upload a `.txt` file in the same format or a `.csv` file (topic in column 1, points in column 2).
  An optional start date spreads them over the days.
- **Blog drafts**: enter how many to write and click **Generate now** (about 2 minutes each, in the
  background; refresh to see them). **Preview** opens the draft on the site (staff only), the title
  opens the normal blog post editor, **Publish** puts it live.

Check every statement marked `[VERIFY]`, and all other facts and figures, before publishing.
If a topic fails, the reason is in **Blog topics**, column **Last message**.

## 3. Schedule
The 9:00 AM run is a Celery beat task (`daily-blog-drafts` in `CELERY_BEAT_SCHEDULE`), so it runs
on the live server as long as `celery.service` (worker with `-B`) is running. To use another hour,
set `BLOG_DRAFTS_HOUR=10` (for example) in `.env` and restart Celery.

Manual run: `python manage.py generate_blog_drafts`
