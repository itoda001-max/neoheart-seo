import json, os, secrets, urllib.error, urllib.parse as u, urllib.request as r
CONF = "/etc/neoheart-seo/sites.json"
BACK = "http://127.0.0.1:8765/"
def call(url, form=None, token=None):
    q = r.Request(url, u.urlencode(form).encode() if form else None)
    if token: q.add_header("Authorization", "Bearer " + token)
    try: return json.load(r.urlopen(q, timeout=25))
    except urllib.error.HTTPError as e:
        return {"error": json.loads(e.read() or b"{}").get("error", e.code)}
TOKEN = "https://oauth2.googleapis.com/token"
site = [s for s in json.load(open(CONF)) if s["id"] == "neoheart"][0]
path = os.path.join(os.path.dirname(CONF), site["oauth"])
old = json.load(open(path))
app = {"client_id": old["id"], "client_secret": old["secret"]}
now = call(TOKEN, dict(app, grant_type="refresh_token", refresh_token=old["refresh"]))
print("CURRENT:", now.get("error", "OK"))
state = secrets.token_hex(8)
print("OPEN THIS URL:\nhttps://accounts.google.com/o/oauth2/v2/auth?" + u.urlencode({
    "client_id": old["id"], "redirect_uri": BACK, "response_type": "code", "state": state,
    "scope": "https://www.googleapis.com/auth/webmasters.readonly",
    "access_type": "offline", "prompt": "consent"}))
got = u.parse_qs(u.urlsplit(input("PASTE RESULT URL: ").strip()).query)
if got.get("state") != [state] or "code" not in got: raise SystemExit("NG: URL")
new = call(TOKEN, dict(app, grant_type="authorization_code", code=got["code"][0], redirect_uri=BACK))
if "refresh_token" not in new: raise SystemExit("NG: %s" % new.get("error"))
seen = call("https://www.googleapis.com/webmasters/v3/sites", token=new["access_token"])
if site["property"] not in [s["siteUrl"] for s in seen.get("siteEntry", [])]:
    raise SystemExit("NG: this Google account cannot read " + site["property"])
info = os.stat(path)
fd = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f: json.dump(dict(old, refresh=new["refresh_token"]), f)
os.chown(path + ".new", info.st_uid, info.st_gid)
os.replace(path, path + ".old")
os.replace(path + ".new", path)
print("SAVED")
