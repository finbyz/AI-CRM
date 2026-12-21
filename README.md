# AI CRM

AI sales and marketing engine for ERPNext, built on [FinByzAI](https://github.com/finbyz/finbyzai).

AI CRM is one of the engines that install on top of the FinByzAI hub. FinByzAI holds the AI side (models,
agents, prompts, knowledge base, Flow). AI CRM adds the sales, marketing and hiring work that uses it: social
media posts, YouTube and Reddit monitoring, lead follow-ups and resume ranking, all as normal Frappe doctypes
inside your ERPNext site.

Publisher: FinByz Tech Pvt Ltd, https://finbyz.tech. Licence: GPL v3.

## What it adds

### Content Hub and social media posts
- **Content Hub**: research a topic with a FinByzAI agent, collect ideas (Content Hub Idea) and generate drafts.
- **Social Media Post**: write or generate a post, attach images or AI-rendered slides, and schedule it.
  A job every 10 minutes publishes due posts to the connected accounts.
- **LinkedIn Integration** and **Twitter Integration**: OAuth 2.0 connections (X uses OAuth 2.0 with PKCE and
  chunked media upload). Markdown is stripped for platforms that do not render it.
- **Creative Template** and the creative renderer: the AI fills a slide or one-page layout, and headless
  Chromium (Playwright) renders it to PNG slides or a PDF.

### YouTube monitoring
- **YouTube Settings**, **YouTube Channel**, **YouTube Videos**: watch chosen channels, fetch new videos,
  read their transcripts and let an agent pick the relevant ones and suggest content ideas. Runs hourly.
- Flow tool `get_youtube_video_transcription`, so any FinByzAI agent can read a YouTube transcript.

### Reddit monitoring
- **Reddit Integration**, **Subreddit**, **Reddit Post**: fetch new posts from chosen subreddits every hour,
  draft comments with an agent and, where auto-comment is on, post them after a set delay. Daily counters reset
  each day.

### Leads and communication
- **Communication Log**: when a Lead or Customer is created, an agent drafts the next follow-up step.
- **Email Sending Schedule** and **Mail Schedule**: queue AI-written emails and send them on schedule.
- **Lead Dashboard**, **Lead MIS** and **Lead Page**: desk pages with lead analytics.

### Resume Ranker (HRMS)
- Adds AI fields to Job Opening (required skills) and Job Applicant (score, skill analysis, summary).
- When a resume is attached to a Job Applicant, a background job reads it (PDF, Word, misnamed files) and
  scores the candidate against the opening's required skills. Unreadable resumes are flagged.

### Roles
- **Social Media Manager** role for the content and posting doctypes.

## Requirements
- Frappe Framework 16 and ERPNext 16
- Frappe HR (hrms) 16, for the Resume Ranker fields on Job Opening and Job Applicant
- FinByzAI (`finbyzai`), with at least one AI model and the agents set up in its settings
- For the creative renderer: Playwright and Chromium on the server (see below)

## Installation

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app https://github.com/finbyz/finbyzai.git --branch version-16
bench get-app https://github.com/finbyz/AI-CRM.git --branch version-16
bench --site your-site install-app finbyzai
bench --site your-site install-app ai_crm
```

Make sure the scheduler is on (`bench --site your-site enable-scheduler`): posting, YouTube and Reddit jobs
run from it.

### Creative rendering (Playwright and Chromium)
The install patch tries to set this up. If it could not, run once per server from the bench folder:

```bash
./env/bin/pip install playwright
PLAYWRIGHT_BROWSERS_PATH=$PWD/env/playwright-browsers ./env/bin/python -m playwright install chromium-headless-shell
sudo apt-get install -y libnss3 libnspr4 libatk1.0-0t64 libatk-bridge2.0-0t64 libxcomposite1 libxdamage1 \
    libxfixes3 libxrandr2 libgbm1 libxkbcommon0 libasound2t64 libatspi2.0-0t64
```

The renderer looks for browsers in `env/playwright-browsers`, so web and background workers share one
install. The apt package names are for Ubuntu 24.04.

## Set-up
1. In FinByzAI, set up a model and the agents you want to use.
2. Open **Content Hub Setting**. On the **Brand** tab, enter your company name, a line about what you do,
   website, contact email, tagline, logos and three colours. Creatives, AI prompts and the chat agent use
   these, so nothing about another company is built in. Then choose the agent for each job (ideas, research, posts, revisions,
   images, YouTube ideas, resume ranking and skill extraction). Add your brand voice and approver roles.
3. Social posting: open **LinkedIn Integration** or **Twitter Integration**, enter your app's client ID and
   secret, and complete the OAuth sign-in.
4. YouTube: open **YouTube Settings**, add your YouTube API key, the channels to watch, the analysis agent and
   a relevance prompt.
5. Reddit: open **Reddit Integration**, enter your Reddit app credentials, then add **Subreddit** records with
   the comment agent. Auto-comment is off until you tick it on a subreddit.
6. Resume ranking: fill the required skills on a Job Opening; new resumes on its applicants are scored.
7. Chat agent (optional): on the Brand tab, name the Flow knowledge base it should answer from.

## Security
- Client secrets, access tokens and refresh tokens for LinkedIn, X, Reddit and YouTube are Password fields,
  stored encrypted by Frappe and never shown in the form. An upgrade patch moves values saved by older
  versions into the encrypted store.
- Each site connects its own developer apps and accounts; no keys ship with the app.

## Optional integration
- The Content Hub option that drafts website pages appears only when the `finbyzweb` app (FinByz's website
  app, with its `NextJS Page` doctype) is installed. Social posts and everything else work without it.

## Development

```bash
cd apps/ai_crm
pre-commit install
```

Code style: ruff, eslint, prettier, pyupgrade.

## Support
https://finbyz.tech/contact

## Licence
GNU General Public License v3.0. See [LICENSE](LICENSE).
