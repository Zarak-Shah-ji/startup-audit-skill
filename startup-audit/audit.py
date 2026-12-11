"""startup-audit helper: the sign-up inbox, the log, the email, drafting or sending, replies, and X links.

    python3 audit.py inbox                                   the address to sign up with (AgentMail)
    python3 audit.py mail [--from acme] [--since 2026-12-04T10:00] [--wait 180]
                                                             newest matching sign-up email: subject, links, codes
    python3 audit.py seen <domain|@handle|email> ...         exit 1 if any was audited or opted out
    python3 audit.py add <record.json>                       log one audit (fields in SKILL.md, Step 6)
    python3 audit.py email <domain>                          print the email exactly as it would go
    python3 audit.py send <domain> [--dry-run]               draft it in your mailbox (default) or send it,
                                                             after the cap, opt-out and bounce checks
    python3 audit.py replies [--days 14]                     read your inbox: replies, bounces, opt-outs, answers
                                                             to the share ask; marks drafts you've since sent
    python3 audit.py followup <domain> [--first Ana] [--dry-run]
                                                             the share-on-X ask, in their thread, to a positive reply
    python3 audit.py followup <domain> --none                no follow-up (negative, pushback, or yours to answer)
    python3 audit.py mark <domain> key=value ...             set fields, e.g. share=yes x_handles=@ana
    python3 audit.py x-reply <post link> "<text>"            X reply link, pre-filled (you click Reply)
    python3 audit.py x-follow <handle>                       X follow link (you click Follow)
    python3 audit.py x-post "<text>"                         X post link (you click Post)
    python3 audit.py reply-opened <domain>                   note that you opened the X reply
    python3 audit.py followers <count> [@h1 @h2 ...]         today's follower count + the newest handles seen
    python3 audit.py stats [--days N]                        the numbers

Settings are in config.json (copy config.example.json). Secrets are never in a file:
    AGENTMAIL_API_KEY     env var, or the macOS Keychain item "agentmail-api-key"
    AUDIT_MAIL_PASSWORD   env var, or the macOS Keychain item "startup-audit-mail" (account = from_address):
                          the mailbox's app password
"""
import datetime as dt, email, email.header, email.utils, html as H, imaplib, json, os, pathlib, re, smtplib
import subprocess, sys, time, urllib.parse, urllib.request
from email.message import EmailMessage

HERE = pathlib.Path(__file__).resolve().parent
CONFIG = HERE / "config.json"
AM = "https://api.agentmail.to/v0"
NO_WORDS = re.compile(r"\b(no thanks|not interested|unsubscribe|please stop|stop emailing|remove me|"
                      r"don'?t (email|contact))\b|^\s*no[.!]?\s*$", re.I | re.M)
FREEMAIL = {"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "yahoo.com", "icloud.com",
            "proton.me", "protonmail.com"}
LOGO_CID = "logo@startup-audit"


# ---------- settings and storage ----------

def cfg():
    if not CONFIG.exists():
        raise SystemExit("No config.json yet: copy config.example.json to config.json and fill it in (SKILL.md → Setup).")
    return json.loads(CONFIG.read_text())


def data(name):
    return pathlib.Path(cfg().get("data_dir") or HERE).expanduser() / name


def load(name, default):
    p = data(name)
    return json.loads(p.read_text()) if p.exists() else default


def save(name, value):
    p = data(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n")


def today():
    return dt.date.today().isoformat()


def now():
    return dt.datetime.now().isoformat(timespec="seconds")


def secret(env, service, account=None):
    if os.environ.get(env):
        return os.environ[env]
    cmd = ["security", "find-generic-password", "-s", service, "-w"] + (["-a", account] if account else [])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        r = None
    if not r or r.returncode:
        raise SystemExit(f"Secret not found: set {env}, or add the Keychain item '{service}' (SKILL.md → Setup).")
    return r.stdout.strip()


def mail_password(c):
    return secret("AUDIT_MAIL_PASSWORD", "startup-audit-mail", c["from_address"])


def norm_domain(s):
    s = re.sub(r"^https?://", "", s.strip().lower()).split("/")[0]
    return s[4:] if s.startswith("www.") else s


def find(audits, domain):
    d = norm_domain(domain)
    for a in audits:
        if a["domain"] == d:
            return a
    raise SystemExit(f"no audit logged for {d}")


def opt(args, name, default):
    return args[args.index(name) + 1] if name in args else default


def first_name(full):
    return (full or "").split()[0] if full else ""


# ---------- the sign-up inbox (AgentMail: receive only, it does not allow cold outreach) ----------

def am_get(path):
    key = secret("AGENTMAIL_API_KEY", "agentmail-api-key")
    req = urllib.request.Request(AM + path, headers={"Authorization": "Bearer " + key})
    return json.load(urllib.request.urlopen(req, timeout=30))


def signup_inbox():
    box = cfg().get("signup_inbox")
    if not box:
        raise SystemExit("config.json signup_inbox isn't set (SKILL.md → Setup).")
    return box


def cmd_inbox():
    print(signup_inbox())


def cmd_mail(args):
    inbox = urllib.parse.quote(signup_inbox())
    frm, since = opt(args, "--from", "").lower(), opt(args, "--since", "")
    end = time.time() + int(opt(args, "--wait", "0"))
    while True:
        msgs = am_get(f"/inboxes/{inbox}/messages?limit=20")["messages"]
        hits = [m for m in msgs
                if frm in (m.get("from", "") + " " + m.get("subject", "")).lower()
                and (not since or m["timestamp"][:19] >= since[:19])]
        if hits or time.time() >= end:
            break
        time.sleep(10)
    if not hits:
        raise SystemExit("no matching email yet")
    m = hits[0]
    d = am_get(f"/inboxes/{inbox}/messages/{urllib.parse.quote(m['message_id'], safe='')}")
    body = (d.get("text") or "") + "\n" + (d.get("html") or "")
    links = list(dict.fromkeys(re.findall(r"https?://[^\s\"'<>)\]]+", body)))
    key = re.compile(r"verif|confirm|activat|magic|login|sign-?in|token|auth|callback|valid", re.I)
    print("From:   ", m["from"])
    print("Subject:", m["subject"])
    print("Time:   ", m["timestamp"])
    print("Likely links:", *[l for l in links if key.search(l)][:5] or ["(none)"], sep="\n  ")
    codes = re.findall(r"(?<![\w#/-])(\d{4,8})(?![\w/-])", d.get("text") or d.get("preview") or "")
    print("Codes:  ", ", ".join(dict.fromkeys(codes)) or "(none)")
    print("Text:   ", re.sub(r"\s+", " ", d.get("text") or m.get("preview") or "")[:500])


# ---------- the log ----------

def cmd_seen(args):
    audits, out = load("audits.json", []), load("optout.json", [])
    hit = False
    for q in args:
        ql = q.lower().lstrip("@")
        for a in audits:
            keys = {a["domain"], (a.get("email") or "").lower(), *[h.lower().lstrip("@") for h in a.get("x_handles", [])]}
            if ql in keys or norm_domain(q) == a["domain"]:
                print(f"SEEN  {q}: audited {a['date']} ({a['name']}), {a.get('status')}")
                hit = True
        for o in out:
            if ql == o.lower().lstrip("@") or norm_domain(q) == norm_domain(o):
                print(f"OPTED OUT  {q}")
                hit = True
    if not hit:
        print("new")
    sys.exit(1 if hit else 0)


REQUIRED = ("name", "url", "source", "where", "findings")


def cmd_add(path):
    r = json.loads(pathlib.Path(path).read_text())
    skip = r.get("skip")  # audited (or dropped) with nothing worth sending: logged so it's never revisited
    missing = [k for k in (("name", "url") if skip else REQUIRED) if not r.get(k)]
    if missing:
        raise SystemExit(f"missing: {missing}")
    if not skip and (not 1 <= len(r["findings"]) <= 3
                     or not all(f.get("issue") and f.get("fix") for f in r["findings"])):
        raise SystemExit("findings: 1 to 3, each with an issue and a fix")
    r["domain"] = norm_domain(r.get("domain") or r["url"])
    r.setdefault("date", today())
    r.setdefault("x_handles", [])
    r.setdefault("email", None)
    r.setdefault("findings", [])
    r["status"] = f"skipped: {skip}" if skip else ("ready" if r["email"] else "no email")
    audits = load("audits.json", [])
    if any(a["domain"] == r["domain"] for a in audits):
        raise SystemExit(f"{r['domain']} is already in the log")
    audits.insert(0, r)
    save("audits.json", audits)
    print(f"logged {r['domain']} ({r['status']})")


def cmd_mark(domain, pairs):
    audits = load("audits.json", [])
    a = find(audits, domain)
    for kv in pairs:
        k, v = kv.split("=", 1)
        a[k] = [h for h in v.split(",") if h] if k == "x_handles" else v
    save("audits.json", audits)
    print(f"{a['name']}: " + ", ".join(pairs))


def cmd_reply_opened(domain):
    cmd_mark(domain, [f"x_reply_opened={today()}"])


# ---------- the email ----------

def logo_path(c):
    p = c.get("logo")
    p = p and (HERE / p).expanduser()
    return p if p and p.exists() else None


def build(a, c):
    """(subject, plain text, html). Findings as a bold title, the issue under it and Fix: on its own line."""
    n = len(a["findings"])
    subject = f"One thing I noticed trying {a['name']}" if n == 1 else f"{n} things I noticed trying {a['name']}"
    hi = f"Hi {first_name(a.get('founder'))}," if a.get("founder") else f"Hi {a['name']} team,"
    walk = a.get("walk") or "sign up and go through it the way a new user would"
    intro = (f"I saw {a['name']} {a['where']} and had my AI agent {walk}. "
             f"It ran into {'one thing' if n == 1 else f'{n} things'} worth a look:")
    outro = c.get("outro", "Nothing to sell, just notes.")
    url = f"https://x.com/{c['x_handle'].lstrip('@')}" if c.get("x_handle") else ""
    name = c.get("from_name", "")
    dot = lambda s: s.strip().rstrip(".") + "."

    text = [hi, "", intro, ""]
    for i, f in enumerate(a["findings"], 1):
        title = f.get("title", "").strip().rstrip(".")
        text += [f"{i}. {title}", dot(f["issue"])] if title else [f"{i}. {dot(f['issue'])}"]
        text += [f"Fix: {dot(f['fix'])}", ""]
    text += [f"{outro} {url}".strip(), "", name]

    p = lambda s, after=14: f'<p style="margin:0 0 {after}px">{s}</p>'
    h = [p(H.escape(hi)), p(H.escape(intro), 18)]
    for i, f in enumerate(a["findings"], 1):
        title = f.get("title", "").strip().rstrip(".")
        h += ([p(f"<b>{i}. {H.escape(title)}</b>", 4), p(H.escape(dot(f["issue"])), 6)] if title
              else [p(f"<b>{i}.</b> {H.escape(dot(f['issue']))}", 6)])
        h += [p(f"<b>Fix:</b> {H.escape(dot(f['fix']))}", 20)]
    link = f' <a href="{url}">{url.replace("https://", "")}</a>' if url else ""
    logo = (f'<img src="cid:{LOGO_CID}" width="28" height="28" alt="" '
            'style="display:block;width:28px;height:28px;margin-top:8px;border:0">') if logo_path(c) else ""
    h += [p(H.escape(outro) + link), p(H.escape(name) + logo, 0)]
    return subject, "\n".join(text), "<div>\n" + "\n".join(h) + "\n</div>"


def with_logo(msg, c):
    """A linked image gets blocked by most mail apps; an embedded one shows."""
    lp = logo_path(c)
    if lp:
        msg.get_payload()[-1].add_related(lp.read_bytes(), "image", "png", cid=f"<{LOGO_CID}>",
                                          disposition="inline", filename=lp.name)
    return msg


def cmd_email(domain):
    c = cfg()
    a = find(load("audits.json", []), domain)
    s, b, _ = build(a, c)
    print(f"To: {a.get('email')}\nSubject: {s}\n\n{b}")


def out_today(audits):
    """Emails that left (or were drafted) today: drafts count against the cap too."""
    return sum(1 for a in audits if (a.get("sent_at") or a.get("drafted_at") or "")[:10] == today())


def cap_today(audits, c):
    ramp = c.get("ramp", [5, 10, 15])
    started = [dt.date.fromisoformat((a.get("sent_at") or a.get("drafted_at"))[:10])
               for a in audits if a.get("sent_at") or a.get("drafted_at")]
    week = (dt.date.today() - min(started)).days // 7 if started else 0
    return min(ramp[min(week, len(ramp) - 1)], int(c.get("max_per_day", 15)))


def imap(c):
    im = imaplib.IMAP4_SSL(c.get("imap_host", "imap.gmail.com"), int(c.get("imap_port", 993)))
    im.login(c["from_address"], mail_password(c))
    return im


def cmd_send(domain, dry):
    c, audits, out = cfg(), load("audits.json", []), load("optout.json", [])
    a = find(audits, domain)
    frm = c.get("from_address")
    if not frm:
        raise SystemExit("config.json from_address isn't set (SKILL.md → Setup)")
    if a["status"].startswith("skipped"):
        raise SystemExit(a["status"])
    if not a.get("email"):
        raise SystemExit("no published email for this startup: X reply only")
    if a.get("sent_at") or a.get("drafted_at"):
        raise SystemExit(f"already {'sent ' + a['sent_at'] if a.get('sent_at') else 'drafted ' + a['drafted_at']}")
    to = a["email"].lower()
    if any(to == o.lower() or norm_domain(to.split("@")[-1]) == norm_domain(o) for o in out):
        raise SystemExit("opted out")
    n, cap = out_today(audits), cap_today(audits, c)
    if n >= cap:
        raise SystemExit(f"today's cap reached ({n} of {cap})")
    recent = [x for x in audits if x.get("sent_at")][:50]
    bounced = sum(1 for x in recent if x.get("bounced"))
    if len(recent) >= 10 and bounced / len(recent) > float(c.get("max_bounce_rate", 0.05)):
        raise SystemExit(f"stopped: {bounced} of the last {len(recent)} bounced. Check where the addresses came from.")
    subject, body, html_body = build(a, c)
    msg = EmailMessage()
    msg["From"] = email.utils.formataddr((c.get("from_name", ""), frm))
    msg["To"] = a["email"]
    msg["Subject"] = subject
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain=frm.split("@")[1])
    msg["List-Unsubscribe"] = f"<mailto:{frm}?subject=no>"
    msg.set_content(body)
    msg.add_alternative(html_body, subtype="html")
    with_logo(msg, c)
    mode = c.get("send_mode", "draft")
    if dry:
        print(msg)
        print(f"\n(dry run · mode {mode} · {n} of {cap} today)")
        return
    if mode == "send":
        with smtplib.SMTP_SSL(c.get("smtp_host", "smtp.gmail.com"), int(c.get("smtp_port", 465)), timeout=60) as s:
            s.login(frm, mail_password(c))
            s.send_message(msg)
        a["sent_at"], a["status"] = now(), "sent"
        done = f"sent to {a['email']}"
    else:
        im = imap(c)
        try:
            typ, resp = im.append(f'"{c.get("drafts_folder", "[Gmail]/Drafts")}"', "(\\Draft)",
                                  imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        finally:
            im.logout()
        if typ != "OK":
            raise SystemExit(f"couldn't save the draft: {resp}")
        a["drafted_at"], a["status"] = now(), "drafted"
        done = f"draft saved for {a['email']} (read it, then send it from your mail app)"
    a["message_id"], a["subject"] = msg["Message-ID"], subject
    save("audits.json", audits)
    print(f"{done} · {n + 1} of {cap} today")


# ---------- results ----------

def text_of(m):
    text = ""
    for part in (m.walk() if m.is_multipart() else [m]):
        if part.get_content_type() == "text/plain":
            text += part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
    return text


def subject_of(m):
    return str(email.header.make_header(email.header.decode_header(m.get("Subject", ""))))


def mark_sent_drafts(im, c, audits, since, found):
    """In draft mode you press Send yourself: find those emails in the Sent folder."""
    waiting = {a["subject"]: a for a in audits if a.get("drafted_at") and not a.get("sent_at")}
    if not waiting:
        return
    if im.select(f'"{c.get("sent_folder", "[Gmail]/Sent Mail")}"', readonly=True)[0] != "OK":
        found.append("(couldn't open the sent folder: set sent_folder in config.json)")
        return
    _, ids = im.search(None, f'(SINCE "{since}")')
    for i in ids[0].split():
        _, d = im.fetch(i, "(BODY.PEEK[HEADER])")
        m = email.message_from_bytes(d[0][1])
        a = waiting.get(subject_of(m))
        if a and email.utils.parseaddr(m.get("To", ""))[1].lower() == a["email"].lower():
            a["sent_at"], a["status"] = now(), "sent"
            a["message_id"] = m.get("Message-ID") or a.get("message_id")
            found.append(f"SENT     {a['email']} ({a['name']}): you sent the draft")


def cmd_replies(args):
    c, audits, out = cfg(), load("audits.json", []), load("optout.json", [])
    frm = c["from_address"].lower()
    since = (dt.date.today() - dt.timedelta(days=int(opt(args, "--days", "14")))).strftime("%d-%b-%Y")
    found = []
    im = imap(c)
    try:
        mark_sent_drafts(im, c, audits, since, found)
        by_email = {a["email"].lower(): a for a in audits if a.get("email") and a.get("sent_at")}
        by_dom = {e.split("@")[1]: a for e, a in by_email.items() if e.split("@")[1] not in FREEMAIL}
        by_name = {a["name"].lower(): a for a in by_email.values()}
        im.select("INBOX", readonly=True)
        _, ids = im.search(None, f'(SINCE "{since}")')
        for i in ids[0].split():
            _, d = im.fetch(i, "(BODY.PEEK[])")
            m = email.message_from_bytes(d[0][1])
            sender = email.utils.parseaddr(m.get("From", ""))[1].lower()
            text = text_of(m)
            if sender.startswith(("mailer-daemon", "postmaster")):
                for addr, a in by_email.items():
                    if addr in text.lower() and not a.get("bounced"):
                        a["bounced"], a["status"] = today(), "bounced"
                        found.append(f"BOUNCED  {addr}")
                continue
            if sender == frm:  # our own copy
                continue
            a = by_email.get(sender) or by_dom.get(sender.split("@")[-1])
            if not a:  # founders often answer from another address: match the subject we sent
                hit = re.search(r"noticed trying (.+?)\s*$", subject_of(m))
                a = hit and by_name.get(hit.group(1).strip().lower())
            if not a:
                continue
            first = text.split("\nOn ")[0].strip()  # drop the quoted original
            mid, refs = m.get("Message-ID", ""), m.get("References", "")
            if a.get("replied"):
                if (a.get("followup_at") and not a.get("share_reply") and mid != a.get("reply_msgid")
                        and email.utils.parsedate_to_datetime(m["Date"]).astimezone().replace(tzinfo=None)
                        > dt.datetime.fromisoformat(a["followup_at"])):
                    a["share_reply"], a["share_reply_msgid"] = re.sub(r"\s+", " ", first)[:300], mid
                    found.append(f"SHARE?   {sender} ({a['name']}): {a['share_reply'][:160]}")
                continue
            a["replied"], a["reply"] = today(), re.sub(r"\s+", " ", first)[:300]
            a["reply_msgid"], a["reply_refs"], a["reply_text"], a["reply_from"] = mid, refs, first[:2000], sender
            if NO_WORDS.search(first[:200]):
                a["status"] = "said no"
                if sender not in out:
                    out.append(sender)
                found.append(f"NO       {sender}: {a['reply'][:80]}")
            else:
                a["status"] = "replied"
                found.append(f"REPLIED  {sender} ({a['name']}): {a['reply'][:160]}")
    finally:
        im.logout()
    save("audits.json", audits)
    save("optout.json", out)
    print("\n".join(found) or "no new replies")


FOLLOWUP = ("Hi {first},\n\n"
            "Glad it was useful. I've been sharing on X what my agent finds when it tries new products. "
            "Would you mind if I posted what it found on {name} and tagged you?{ask} "
            "I'm @{me} there.\n\n{sign}")


def cmd_followup(domain, args):
    """One email per positive reply, in their thread. Nothing to negatives or pushback, never twice."""
    c, audits, out = cfg(), load("audits.json", []), load("optout.json", [])
    a = find(audits, domain)
    if a.get("followup"):
        raise SystemExit(f"follow-up already decided: {a['followup']}")
    if "--none" in args:
        a["followup"] = "none"
        save("audits.json", audits)
        print(f"{a['name']}: no follow-up")
        return
    if not c.get("x_handle"):
        raise SystemExit("config.json x_handle isn't set: the share ask needs your X handle")
    if not a.get("replied") or a.get("status") in ("said no", "bounced"):
        raise SystemExit(f"no positive reply logged (status {a.get('status')})")
    if not a.get("reply_msgid"):
        raise SystemExit("their reply's Message-ID isn't logged: run `audit.py replies` first")
    frm = c["from_address"]
    to = a.get("reply_from") or a["email"]
    if any(o.lower() in (to.lower(), to.split("@")[-1].lower(), a["email"].lower()) for o in out):
        raise SystemExit("opted out")
    first = opt(args, "--first", "") or first_name(a.get("founder"))
    body = FOLLOWUP.format(first=first or f"{a['name']} team", name=a["name"], me=c["x_handle"].lstrip("@"),
                           ask="" if a.get("x_handles") else " What's your X handle?",
                           sign=first_name(c.get("from_name")) or c.get("from_name", ""))
    subj = re.sub(r"^(re:\s*)+", "", a.get("subject") or f"noticed trying {a['name']}", flags=re.I)
    msg = EmailMessage()
    msg["From"] = email.utils.formataddr((c.get("from_name", ""), frm))
    msg["To"] = to
    msg["Subject"] = "Re: " + subj
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid(domain=frm.split("@")[1])
    msg["In-Reply-To"] = a["reply_msgid"]
    msg["References"] = " ".join(x for x in [a.get("reply_refs") or a.get("message_id", ""), a["reply_msgid"]] if x)
    msg.set_content(body)
    if "--dry-run" in args:
        print(f"To: {to}\nSubject: {msg['Subject']}\n\n{body}")
        return
    with smtplib.SMTP_SSL(c.get("smtp_host", "smtp.gmail.com"), int(c.get("smtp_port", 465)), timeout=60) as s:
        s.login(frm, mail_password(c))
        s.send_message(msg)
    a["followup_at"], a["followup"], a["followup_msgid"] = now(), "sent", msg["Message-ID"]
    save("audits.json", audits)
    print(f"follow-up sent to {to} ({a['name']})")


def cmd_followers(args):
    count, handles = int(args[0]), [h.lower().lstrip("@") for h in args[1:]]
    snaps = load("followers.json", {"snapshots": [], "first_seen": {}})
    snaps["snapshots"] = [s for s in snaps["snapshots"] if s["date"] != today()]
    snaps["snapshots"].insert(0, {"date": today(), "followers": count})
    new = [h for h in handles if h not in snaps["first_seen"]]
    for h in new:
        snaps["first_seen"][h] = today()
    save("followers.json", snaps)
    audits, credited = load("audits.json", []), []
    for a in audits:
        for h in a.get("x_handles", []):
            h = h.lower().lstrip("@")
            seen = snaps["first_seen"].get(h)
            if seen and seen >= a["date"] and not a.get("followed"):  # only a follow first seen after we wrote
                a["followed"], a["followed_by"] = seen, h
                credited.append(f"@{h} ({a['name']})")
    save("audits.json", audits)
    print(f"{count} followers today · {len(new)} new handles seen · credited: {', '.join(credited) or 'none'}")


def cmd_stats(args):
    c, audits, snaps = cfg(), load("audits.json", []), load("followers.json", {"snapshots": []})
    days = opt(args, "--days", "")
    cut = (dt.date.today() - dt.timedelta(days=int(days))).isoformat() if days else ""
    audits = [a for a in audits if a["date"] >= cut]
    sent = [a for a in audits if a.get("sent_at")]
    touched = [a for a in audits if a.get("sent_at") or a.get("x_reply_opened")]
    rep = [a for a in sent if a.get("replied") and a.get("status") != "said no"]
    fu = [a for a in sent if a.get("followup") == "sent"]
    pct = lambda n, d: f"{n} of {d}" + (f" ({100 * n / d:.0f}%)" if d else "")
    print(f"Startups audited:        {len(audits)}")
    print(f"Emails sent:             {len(sent)}   bounced {sum(1 for a in sent if a.get('bounced'))}"
          f"   drafts waiting {sum(1 for a in audits if a.get('drafted_at') and not a.get('sent_at'))}")
    print(f"X reply links opened:    {sum(1 for a in audits if a.get('x_reply_opened'))}")
    print(f"Replies to the email:    {pct(len(rep), len(sent))}   said no {sum(1 for a in sent if a.get('status') == 'said no')}")
    print(f"Share asks sent:         {len(fu)}   answered {sum(1 for a in fu if a.get('share_reply'))}   "
          f"said yes {sum(1 for a in fu if a.get('share') == 'yes')}")
    if c.get("x_handle"):
        print(f"Followed @{c['x_handle'].lstrip('@')}: {pct(sum(1 for a in touched if a.get('followed')), len(touched))}")
    s = snaps["snapshots"]
    if s:
        old = next((x for x in s if cut and x["date"] <= cut), s[-1])
        print(f"Followers now:           {s[0]['followers']} ({s[0]['date']}), "
              f"{s[0]['followers'] - old['followers']:+d} since {old['date']}")


# ---------- X links: X bans scripted clicks, so you click Reply, Post and Follow yourself ----------

def x_link(kind, args):
    q = urllib.parse.quote
    if kind == "x-follow":
        return f"https://x.com/intent/follow?screen_name={q(args[0].lstrip('@'))}"
    text = args[-1]
    problems = [w for w in ("http://", "https://", "#") if w in text]
    if len(text) > 280:
        problems.append(f"{len(text)} characters (280 max)")
    if problems:
        print("check:", ", ".join(problems), file=sys.stderr)
    if kind == "x-post":
        return f"https://x.com/intent/tweet?text={q(text)}"
    pid = re.search(r"(\d{8,})", args[0])
    if not pid:
        raise SystemExit("give the post's link or id")
    return f"https://x.com/intent/tweet?in_reply_to={pid.group(1)}&text={q(text)}"


if __name__ == "__main__":
    argv = sys.argv[1:]
    if not argv:
        raise SystemExit(__doc__)
    cmd, rest = argv[0], argv[1:]
    if cmd == "inbox":
        cmd_inbox()
    elif cmd == "mail":
        cmd_mail(rest)
    elif cmd == "seen":
        cmd_seen(rest)
    elif cmd == "add":
        cmd_add(rest[0])
    elif cmd == "email":
        cmd_email(rest[0])
    elif cmd == "send":
        cmd_send(rest[0], "--dry-run" in rest)
    elif cmd == "replies":
        cmd_replies(rest)
    elif cmd == "followup":
        cmd_followup(rest[0], rest[1:])
    elif cmd == "mark":
        cmd_mark(rest[0], rest[1:])
    elif cmd == "reply-opened":
        cmd_reply_opened(rest[0])
    elif cmd in ("x-reply", "x-follow", "x-post"):
        print(x_link(cmd, rest))
    elif cmd == "followers":
        cmd_followers(rest)
    elif cmd == "stats":
        cmd_stats(rest)
    else:
        raise SystemExit(__doc__)
