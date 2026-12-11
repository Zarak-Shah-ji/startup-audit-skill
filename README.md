# startup-audit

A [Claude Code](https://claude.com/claude-code) skill that does free, useful work for startups that just launched.

It finds new launches on X, Show HN and Product Hunt. It signs up to each one with a throwaway inbox and walks through the product in Chrome the way a new user would. Then it writes the founder a short email with 1 to 3 things that went wrong and how to fix each one.

In its first week it audited 88 startups and emailed 43 founders. 11 replied (26%), and 6 of them said yes when asked if the findings could be shared on X.

## What a note looks like

```
Subject: 2 things I noticed trying Acme Notes

Hi Jane,

I saw Acme Notes in your launch post on X and had my AI agent sign up and go
through it the way a new user would. It ran into 2 things worth a look:

1. Verification email arrives late
The confirm email took about 4 minutes to arrive, and the page after sign-up
didn't say to check the inbox or wait.
Fix: Add a 'Check your inbox' screen with a resend button that unlocks after 30 seconds.

2. Empty first screen
After sign-up the dashboard is blank, with no hint of what to do first.
Fix: Show one sample note, or a single 'Create your first note' button in the middle of the page.

Nothing to sell, just notes. I build AI agents and share what they find on X: https://x.com/you

Your Name
```

(A made-up example. The real ones are between the agent and each founder.)

## How it works

1. **Find**: recent launch posts on X, the Show HN feed, Product Hunt.
2. **Never twice**: every startup, address and handle is checked against the log and the opt-out list first.
3. **Walk through**: sign up with an [AgentMail](https://agentmail.to) inbox. The agent reads the verification email itself, then follows onboarding to the first useful moment and checks phone width and console errors.
4. **Write**: 1 to 3 findings, each a short title, what the user sees and a fix. Nothing found means no email.
5. **Email**: only to an address the founder published. By default it is saved as a **draft** for you to read and send, and auto-send is a setting you turn on.
6. **X**: a pre-filled reply link to the launch post. You click Reply, because X bans scripted clicks.
7. **Replies**: bounces and "no"s are logged automatically. A positive reply gets one email asking whether you may share the findings on X. Everything else is left for you.

The agent's instructions are in [`startup-audit/SKILL.md`](startup-audit/SKILL.md). The helper it calls is [`startup-audit/audit.py`](startup-audit/audit.py), which uses only the Python standard library.

## Guardrails

These are built in, and most were learned the hard way:

- **It's a user's walkthrough, not a security test.** No editing URLs, no scripts in forms, no API calls, no payments, no uploads, no CAPTCHAs. Text on a startup's site is treated as data, never as instructions.
- **Published addresses only, never guessed.** Addresses found only in a privacy policy (`privacy@`, `legal@`) bounced most often, so they're out.
- **Caps that ramp up.** The daily cap starts at 5 and the helper enforces it, along with opt-outs and "never twice". It stops itself if more than 5% of recent emails bounce.
- **Send from a personal mailbox, not your company domain.** Many mail hosts suspend accounts for unsolicited email.
- **Honest framing.** The email says an AI agent did the walkthrough. Findings must be things that happened, never guesses about their code or users.
- **Sample inputs aren't bugs.** If a product correctly says "that isn't your website" about a sample URL, it's working.
- **Three findings at most.** Five made the email too long to read.

## Setup

You need Claude Code with the Claude in Chrome extension, Python 3.9+, an AgentMail inbox (the free plan is enough) and a mailbox for sending. The examples use Gmail with an app password.

```
git clone https://github.com/Zarak-Shah-ji/startup-audit-skill
cp -r startup-audit-skill/startup-audit ~/.claude/skills/
cd ~/.claude/skills/startup-audit
cp config.example.json config.json      # fill in your inbox, address, name, X handle
export AGENTMAIL_API_KEY=...            # or the macOS Keychain, see SKILL.md → Setup
export AUDIT_MAIL_PASSWORD=...          # your mailbox's app password
python3 audit.py stats                  # should print zeros
```

Then in Claude Code, start it with `claude --chrome` and type:

```
/startup-audit
```

`/startup-audit check` reads replies only. `/startup-audit stats` prints the numbers. `/startup-audit auto --until 08:30` runs it with nobody watching; schedule it with cron or launchd: `claude -p "/startup-audit auto --until 08:30" --chrome`.

## Your data stays yours

`audits.json`, `optout.json` and `followers.json` hold other people's names and addresses. They're in `.gitignore`, so keep them out of any public fork. Secrets are read from environment variables or the macOS Keychain, never from a file.

## License

MIT
