# ============ 1. IMPORTS + CONFIG ============
import os, sqlite3, json, datetime, requests, base64, time, re, random, hashlib, hmac, secrets
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, FileResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from collections import defaultdict
import urllib.parse
from auth import SESSIONS

os.environ["FASTAPI_TELEMETRY_ENABLED"] = "false"
os.environ["DO_NOT_TRACK"] = "1"

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
SMS_API_KEY = os.getenv("SMS_API_KEY", "")
AT_API_KEY = os.getenv("AT_API_KEY", "")
GOOGLE_REDIRECT_URI = "https://app.lonmaorbit.co.ke/auth/callback"
DARAJA_KEY = os.getenv("DARAJA_KEY", "")
DARAJA_SECRET = os.getenv("DARAJA_SECRET", "")
DARAJA_SHORTCODE = os.getenv("DARAJA_SHORTCODE", "")
DARAJA_PASSKEY = os.getenv("DARAJA_PASSKEY", "")
DARAJA_CALLBACK = os.getenv("CALLBACK_URL", "https://app.lonmaorbit.co.ke/mpesa/callback")
USE_PROD = os.getenv("DARAJA_ENV", "sandbox") == "production"
AIRTEL_KEY = os.getenv("AIRTEL_KEY", "")
AIRTEL_SECRET = os.getenv("AIRTEL_SECRET", "")
STRIPE_KEY = os.getenv("STRIPE_KEY", "")
ADMIN_EMAIL = "marlonkikuyu@gmail.com"
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
SHOW_RESET_CODE = os.getenv("SHOW_RESET_CODE", "false").lower() == "true"

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["https://app.lonmaorbit.co.ke","https://lonmaorbit.co.ke"], allow_methods=["GET","POST"], allow_headers=["*"])
DB_PATH = os.path.join(os.path.dirname(__file__), "lonma.db")
otp_store = {}

# ============ 2. DATABASE ============
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
conn.execute("CREATE TABLE IF NOT EXISTS products (id INTEGER PRIMARY KEY, name TEXT, price INTEGER, code TEXT, image TEXT, category TEXT, stock INTEGER)")
conn.execute("CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY AUTOINCREMENT, order_no TEXT, name TEXT, phone TEXT, area TEXT, location TEXT, items TEXT, total INTEGER, status TEXT, created TEXT, mpesa_receipt TEXT, checkout_id TEXT, pay_method TEXT)")
conn.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT UNIQUE, name TEXT, password TEXT)")
conn.execute("CREATE TABLE IF NOT EXISTS password_resets (phone TEXT PRIMARY KEY, code TEXT, expires INTEGER)")
conn.execute("CREATE TABLE IF NOT EXISTS reviews (id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER, name TEXT, rating INTEGER, text TEXT, created TEXT)")
conn.execute("CREATE TABLE IF NOT EXISTS promos (id INTEGER PRIMARY KEY, code TEXT, discount REAL)")
conn.execute("CREATE TABLE IF NOT EXISTS community_posts (id INTEGER PRIMARY KEY AUTOINCREMENT, author TEXT, phone TEXT, text TEXT, image TEXT, likes INTEGER DEFAULT 0, reposts INTEGER DEFAULT 0, created TEXT)")
conn.execute("CREATE TABLE IF NOT EXISTS community_comments (id INTEGER PRIMARY KEY AUTOINCREMENT, post_id INTEGER, author TEXT, text TEXT, created TEXT)")
conn.execute("CREATE TABLE IF NOT EXISTS community_likes (post_id INTEGER, phone TEXT, UNIQUE(post_id, phone))")
conn.execute("CREATE TABLE IF NOT EXISTS community_follows (follower TEXT, following TEXT, UNIQUE(follower, following))")
conn.execute("CREATE TABLE IF NOT EXISTS friend_requests (id INTEGER PRIMARY KEY AUTOINCREMENT, sender TEXT, receiver TEXT, status TEXT DEFAULT 'pending', created TEXT, UNIQUE(sender, receiver))")
conn.commit()

# Seed promos
conn.execute("INSERT OR IGNORE INTO promos (id,code,discount) VALUES (1,'LONMA10',10)")
conn.execute("INSERT OR IGNORE INTO promos (id,code,discount) VALUES (2,'WELCOME20',20)")
conn.commit()

# Seed products - ONLY if empty
cur = conn.cursor()
cur.execute("SELECT COUNT(*) FROM products")
if cur.fetchone()[0] == 0:
    PRODS = [
        (1,"Oraimo SpaceBuds N Earbuds",2500,"ORA-001","EARBUDS|#1E40AF","Electronics",50),
        (2,"TCL 32 inch QLED Smart TV",16490,"TCL-002","TV|#1E40AF","Electronics",20),
        (3,"Syinix 43 inch Google TV",22995,"SYI-003","TV|#1E40AF","Electronics",15),
        (4,"JBL Tune 670BTNC Headphones",9995,"JBL-004","HEADPHONES|#1E40AF","Electronics",30),
        (5,"Xiaomi Smart Camera C200",4799,"XIA-005","CAMERA|#1E40AF","Electronics",40),
        (6,"Soko Maize Meal 5Kg",378,"SOK-006","MAIZE|#16A34A","Food & Groceries",100),
        (7,"Basmati Rice 5Kg",1699,"RIC-007","RICE|#16A34A","Food & Groceries",80),
        (8,"Top Fry Vegetable Oil 5L",1299,"OIL-008","OIL|#16A34A","Food & Groceries",70),
        (9,"Detrex Body Wash",850,"DET001","","Bath & Body",50),
        (10,"Diva Lotion",1200,"DIV001","","Skincare",50),
        (11,"Mens Casual Sneakers",1899,"SHO-021","SHOES|#7C3AED","Fashion",40),
        (12,"Ladies Handbag",1299,"BAG-022","BAG|#7C3AED","Fashion",40),
        (13,"Vitamin C 1000mg x20",899,"VIT-031","VITAMIN|#059669","Health & Wellness",80),
        (14,"Pampers Diapers Jumbo Pack",1899,"PAM-041","DIAPER|#F59E0B","Baby & Kids",60),
        (15,"Yoga Mat",999,"YOG-046","YOGA|#DC2626","Sports & Fitness",40),
    ]
    cur.executemany("INSERT INTO products VALUES (?,?,?,?,?,?,?)", PRODS)
    conn.commit()

# ============ 3. HELPERS ============
def hash_pw(pw: str):
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), 100000).hex()
    return f"{salt}:{h}"

def check_pw(pw: str, stored: str):
    if not stored: return False
    if ":" in stored and len(stored.split(":")[0]) == 32:
        try:
            salt, h = stored.split(":")
            nh = hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), 100000).hex()
            return hmac.compare_digest(h, nh)
        except Exception: return False
    return hmac.compare_digest(stored, pw)

def clean_input(s, maxlen=500):
    if not isinstance(s, str): return ""
    s = s.strip()[:maxlen]
    return re.sub(r'[<>\"\'`;]', '', s)

def normalize_phone(p):
    p = p.strip().replace(" ", "")
    if p.startswith("0"): p = "254" + p[1:]
    if p.startswith("+"): p = p[1:]
    return p

def send_sms(to, msg):
    # TODO: plug Africa's Talking / SMS API here
    print(f"[SMS to {to}] {msg}")
    return False

FAILED = defaultdict(list)
BLOCKED = {}
def is_blocked(ip):
    now = time.time()
    FAILED[ip] = [t for t in FAILED[ip] if now - t < 300]
    if ip in BLOCKED and now < BLOCKED[ip]: return True
    if len(FAILED[ip]) >= 5:
        BLOCKED[ip] = now + 900
        return True
    return False
def record_fail(ip): FAILED[ip].append(time.time())

@app.middleware("http")
async def security_middleware(request, call_next):
    path = request.url.path.lower()
    bad = [".env","wp-admin","phpmyadmin",".git","config","admin.php",".sql","wp-login"]
    if any(b in path for b in bad): return HTMLResponse("Not Found", status_code=404)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response

def get_token():
    try:
        base = "https://api.safaricom.co.ke" if USE_PROD else "https://sandbox.safaricom.co.ke"
        r = requests.get(f"{base}/oauth/v1/generate?grant_type=client_credentials", auth=(DARAJA_KEY, DARAJA_SECRET), timeout=10)
        return r.json().get("access_token")
    except Exception: return None

def save_order(order_no, name, raw, area, loc, cart, amount, method):
    conn.execute("INSERT INTO orders (order_no,name,phone,area,location,items,total,status,created,mpesa_receipt,checkout_id,pay_method) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (order_no,name,raw,area,loc,json.dumps(cart)[:2000],amount,'Pending',datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),"",order_no,method))
    conn.commit()

# ============ 4. PAGES ============
def serve_index():
    p = os.path.join(os.path.dirname(__file__), "index.html")
    if os.path.exists(p):
        return FileResponse(p)
    return HTMLResponse("<h2>LONMA ORBIT - Updating...</h2><p>index.html not created yet. Create Part 2 file.</p>", status_code=200)

@app.get("/")
def root(): return serve_index()
@app.get("/home")
def home(): return serve_index()
@app.get("/login.html")
def login_page(): return serve_index()
@app.get("/index.html")
def index_html(): return serve_index()
@app.get("/track/{order_no}")
def track_page(order_no: str): return serve_index()
@app.get("/track")
def track_page2(): return serve_index()

@app.get("/auth/google")
def google_login():
    params = {"client_id": GOOGLE_CLIENT_ID, "redirect_uri": GOOGLE_REDIRECT_URI, "response_type": "code", "scope": "openid email profile", "access_type": "offline", "prompt": "consent"}
    return RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params))

@app.get("/auth/callback")
def google_callback(code: str = ""):
    if not code: return RedirectResponse("/login.html?error=no_code")
    r = requests.post("https://oauth2.googleapis.com/token", data={"code":code,"client_id":GOOGLE_CLIENT_ID,"client_secret":GOOGLE_CLIENT_SECRET,"redirect_uri":GOOGLE_REDIRECT_URI,"grant_type":"authorization_code"}, timeout=10)
    data = r.json()
    u = requests.get("https://oauth2.googleapis.com/tokeninfo?id_token=" + data.get("id_token",""), timeout=10).json()
    email = u.get("email",""); name = u.get("name","Customer")
    if not email: return RedirectResponse("/login.html?error=google_failed")
    cur = conn.cursor()
    cur.execute("SELECT phone FROM users WHERE phone=?", (email,))
    if not cur.fetchone():
        conn.execute("INSERT INTO users (phone,name,password) VALUES (?,?,?)", (email,name,hash_pw(secrets.token_hex(8))))
        conn.commit()
    token = secrets.token_hex(16)
    SESSIONS[token] = {"id": email, "name": name, "email": email, "phone": ""}
    return RedirectResponse(f"/home?token={token}")

@app.post("/api/auth/register")
async def reg(req: Request):
    d = await req.json()
    phone = clean_input(d.get("phone",""),15); name = clean_input(d.get("name",""),50); pwd = d.get("password","").strip()[:50]
    if len(phone) < 10 or len(pwd) < 4: return {"status":"error","message":"Invalid input"}
    cur = conn.cursor()
    cur.execute("SELECT id FROM users WHERE phone=?", (phone,))
    if cur.fetchone(): return {"status":"error","message":"Account already exists. Please Sign In."}
    cur.execute("INSERT INTO users (phone,name,password) VALUES (?,?,?)", (phone,name,hash_pw(pwd))); conn.commit()
    return {"status":"ok","user":{"phone":phone,"name":name},"message":"Account created"}

@app.post("/api/auth/login")
async def log(req: Request):
    ip = req.client.host if req.client else "unknown"
    if is_blocked(ip): return {"status":"error","message":"Too many tries. Wait 15 mins"}
    d = await req.json()
    phone = clean_input(d.get("phone",""),15); pw = d.get("password","").strip()[:50]
    cur = conn.cursor()
    cur.execute("SELECT phone,name,password FROM users WHERE phone=?", (phone,)); row = cur.fetchone()
    if not row or not check_pw(pw,row[2]):
        record_fail(ip); return {"status":"error","message":"Wrong phone or password"}
    if ":" not in (row[2] or ""):
        conn.execute("UPDATE users SET password=? WHERE phone=?", (hash_pw(pw),phone)); conn.commit()
    FAILED[ip] = []
    return {"status":"ok","user":{"phone":row[0],"name":row[1]}}

@app.post("/api/auth/forgot")
async def forgot(req: Request):
    d = await req.json(); phone = clean_input(d.get("phone",""),15)
    cur = conn.cursor(); cur.execute("SELECT id FROM users WHERE phone=?", (phone,))
    if cur.fetchone():
        code = str(random.randint(100000,999999)); expires = int(time.time())+600
        conn.execute("INSERT OR REPLACE INTO password_resets VALUES (?,?,?)", (phone,code,expires)); conn.commit()
        otp_store[phone] = {"code":code,"expires":time.time()+600,"attempts":0}
        sent = send_sms(normalize_phone(phone), f"Your LONMA ORBIT reset code is: {code}. Valid 10 mins.")
        if not sent and SHOW_RESET_CODE: return {"status":"ok","message":"Reset code sent.","code":code,"debug":True}
    return {"status":"ok","message":"If account exists, code sent via SMS."}

@app.post("/api/auth/forgot-reset")
async def forgot_reset(req: Request):
    d = await req.json(); phone = clean_input(str(d.get("phone","")),15); code = str(d.get("code","")).strip(); pwd = str(d.get("new_password","") or d.get("password","") or "").strip()
    if not phone or not code or not pwd: return {"status":"error","message":"Missing fields"}
    if len(pwd) < 4: return {"status":"error","message":"Password must be at least 4 characters"}
    cur = conn.cursor(); cur.execute("SELECT code,expires FROM password_resets WHERE phone=?", (phone,)); row = cur.fetchone()
    if not row: return {"status":"error","message":"No reset request. Request new code."}
    if not hmac.compare_digest(str(row[0]), str(code)): return {"status":"error","message":"Wrong code"}
    if int(time.time()) > row[1]: return {"status":"error","message":"Code expired."}
    conn.execute("UPDATE users SET password=? WHERE phone=?", (hash_pw(pwd),phone))
    conn.execute("DELETE FROM password_resets WHERE phone=?", (phone,)); conn.commit()
    otp_store.pop(phone, None)
    return {"status":"ok","message":"Password reset successful. Please Sign In"}

# ============ 6. PRODUCTS ============
@app.get("/api/health")
def health(): return {"status":"ok","service":"LONMA ORBIT","version":"16.0"}

@app.get("/api/products")
def prods_api():
    cur = conn.cursor(); cur.execute("SELECT id,name,price,code,image,category,stock FROM products")
    out = []
    for r in cur.fetchall():
        cur2 = conn.cursor(); cur2.execute("SELECT AVG(rating), COUNT(*) FROM reviews WHERE product_id=?", (r[0],)); avg = cur2.fetchone()
        out.append({"id":r[0],"name":r[1],"price":r[2],"code":r[3],"image":r[4],"category":r[5],"stock":r[6],"rating":round(avg[0],1) if avg[0] else 0,"reviews":avg[1]})
    return out

@app.get("/api/verify/{code}")
def verify(code: str):
    code = clean_input(code,20).upper()
    cur = conn.cursor(); cur.execute("SELECT name FROM products WHERE code=?", (code,)); row = cur.fetchone()
    return {"valid":True,"product":{"name":row[0]}} if row else {"valid":False}

@app.post("/api/promo/check")
async def promo_check(req: Request):
    d = await req.json(); cur = conn.cursor()
    cur.execute("SELECT discount FROM promos WHERE code=?", (clean_input(d.get("code",""),20).upper(),)); r = cur.fetchone()
    return {"valid":True,"discount":r[0]} if r else {"valid":False}

@app.get("/api/reviews/{pid}")
def get_reviews(pid: int):
    cur = conn.cursor(); cur.execute("SELECT name,rating,text,created FROM reviews WHERE product_id=? ORDER BY id DESC LIMIT 10", (pid,))
    return [{"name":r[0],"rating":r[1],"text":r[2],"created":r[3]} for r in cur.fetchall()]

@app.post("/api/reviews/add")
async def add_review(req: Request):
    d = await req.json()
    try: pid = int(d.get("product_id",0)); rating = int(d.get("rating",5))
    except Exception: return {"status":"error"}
    conn.execute("INSERT INTO reviews (product_id,name,rating,text,created) VALUES (?,?,?,?,?)", (pid,clean_input(d.get("name","Customer"),30),rating,clean_input(d.get("text",""),200),datetime.datetime.now().strftime("%Y-%m-%d"))); conn.commit()
    return {"status":"ok"}

# ============ 7. ORDERS + PAYMENTS ============
@app.get("/api/orders")
def orders_api(phone: str = ""):
    phone = clean_input(phone,15); cur = conn.cursor()
    if phone: cur.execute("SELECT order_no,name,total,status,created FROM orders WHERE phone=? ORDER BY id DESC", (phone,))
    else: cur.execute("SELECT order_no,name,total,status,created FROM orders ORDER BY id DESC LIMIT 50")
    return [{"order_no":r[0],"name":r[1],"total":r[2],"status":r[3],"created":r[4]} for r in cur.fetchall()]

@app.get("/api/track/{order_no}")
def track(order_no: str):
    cur = conn.cursor(); cur.execute("SELECT order_no,total,status,created FROM orders WHERE order_no=?", (clean_input(order_no,20),)); r = cur.fetchone()
    if not r: return {"found":False}
    steps = ["Pending","PAID","Shipped","Delivered"]; idx = steps.index(r[2]) if r[2] in steps else 0
    return {"found":True,"order_no":r[0],"total":r[1],"status":r[2],"created":r[3],"progress":(idx+1)*25}

@app.post("/mpesa/stkpush")
async def stk(req: Request):
    d = await req.json(); raw = clean_input(d.get('phone',''),15)
    phone = normalize_phone(raw)
    try: amount = int(d.get('amount',1))
    except Exception: amount = 1
    if amount < 1 or amount > 500000: return {"status":"error","message":"Invalid amount"}
    if len(phone) != 12: return {"status":"error","message":"Invalid phone"}
    order_no = 'LONMA' + datetime.datetime.now().strftime("%H%M%S")
    save_order(order_no, clean_input(d.get('name','Guest'),50), raw, clean_input(d.get('area',''),20), clean_input(d.get('location',''),100), d.get('cart',[]), amount, 'M-Pesa')
    if DARAJA_KEY and DARAJA_PASSKEY:
        token = get_token()
        if token:
            ts = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
            pwd = base64.b64encode(f"{DARAJA_SHORTCODE}{DARAJA_PASSKEY}{ts}".encode()).decode()
            payload = {"BusinessShortCode":DARAJA_SHORTCODE,"Password":pwd,"Timestamp":ts,"TransactionType":"CustomerPayBillOnline","Amount":amount,"PartyA":phone,"PartyB":DARAJA_SHORTCODE,"PhoneNumber":phone,"CallBackURL":DARAJA_CALLBACK,"AccountReference":order_no,"TransactionDesc":order_no}
            try:
                base = "https://api.safaricom.co.ke" if USE_PROD else "https://sandbox.safaricom.co.ke"
                r = requests.post(f"{base}/mpesa/stkpush/v1/processrequest", json=payload, headers={"Authorization":f"Bearer {token}"}, timeout=15)
                res = r.json()
                if res.get("ResponseCode") == "0":
                    conn.execute("UPDATE orders SET checkout_id=? WHERE order_no=?", (res.get("CheckoutRequestID",order_no),order_no)); conn.commit()
                    return {"status":"ok","message":f"STK sent to {raw}","order_no":order_no}
            except Exception: pass
    return {"status":"ok","message":f"Order {order_no} saved - M-Pesa","order_no":order_no}

@app.api_route("/mpesa/callback", methods=["GET","POST"])
async def callback(request: Request):
    try:
        data = await request.json(); stk = data.get("Body",{}).get("stkCallback",{})
        if stk.get("ResultCode") == 0:
            receipt = ""
            for it in stk.get("CallbackMetadata",{}).get("Item",[]):
                if it.get("Name") == "MpesaReceiptNumber": receipt = it.get("Value")
            conn.execute("UPDATE orders SET status='PAID', mpesa_receipt=? WHERE checkout_id=?", (receipt, stk.get("CheckoutRequestID",""))); conn.commit()
    except Exception: pass
    return {"ResultCode":0,"ResultDesc":"Accepted"}

@app.post("/airtel/stkpush")
async def airtel_push(req: Request):
    d = await req.json(); raw = clean_input(d.get('phone',''),15); phone = normalize_phone(raw)
    try: amount = int(d.get('amount',1))
    except Exception: amount = 1
    if len(phone) != 12: return {"status":"error","message":"Invalid Airtel number"}
    order_no = 'LONMA' + datetime.datetime.now().strftime("%H%M%S")
    save_order(order_no, clean_input(d.get('name','Guest'),50), raw, clean_input(d.get('area',''),20), clean_input(d.get('location',''),100), d.get('cart',[]), amount, 'Airtel')
    return {"status":"ok","message":f"Airtel prompt sent to {raw}. Order {order_no}","order_no":order_no}

@app.post("/card/pay")
async def card_pay(req: Request):
    d = await req.json()
    try: amount = int(d.get('amount',1))
    except Exception: amount = 1
    card_no = clean_input(d.get('card_no',''),19).replace(" ","")
    if len(card_no) < 15: return {"status":"error","message":"Invalid card number"}
    if not d.get('expiry') or not d.get('cvv'): return {"status":"error","message":"Enter expiry and CVV"}
    order_no = 'LONMA' + datetime.datetime.now().strftime("%H%M%S")
    save_order(order_no, clean_input(d.get('name','Guest'),50), clean_input(d.get('phone',''),15), clean_input(d.get('area',''),20), clean_input(d.get('location',''),100), d.get('cart',[]), amount, 'Card')
    return {"status":"ok","message":f"Card payment received - pending. Order {order_no}","order_no":order_no}

# ============ 8. COMMUNITY - ONLY 1x EACH ============
@app.get("/api/community/posts")
def get_posts():
    cur = conn.cursor()
    cur.execute("SELECT id,author,phone,text,image,likes,reposts,created FROM community_posts ORDER BY id DESC LIMIT 50")
    return {"posts":[{"id":r[0],"author":r[1],"phone":r[2],"text":r[3],"image":r[4],"likes":r[5],"reposts":r[6],"created":r[7]} for r in cur.fetchall()]}

@app.post("/api/community/post")
async def create_post(req: Request):
    d = await req.json()
    text = clean_input(d.get("text",""),500); author = clean_input(d.get("author","Customer"),30); phone = clean_input(d.get("phone",""),15)
    if not text or len(text) < 2: return {"status":"error"}
    conn.execute("INSERT INTO community_posts (author,phone,text,image,likes,reposts,created) VALUES (?,?,?,?,0,0,?)", (author,phone,text,str(d.get("image",""))[:200000],datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))); conn.commit()
    return {"status":"ok"}

@app.post("/api/community/like")
async def like_post(req: Request):
    d = await req.json()
    try: pid = int(d.get("post_id",0))
    except Exception: return {"status":"error"}
    phone = clean_input(d.get("phone",""),15); cur = conn.cursor()
    cur.execute("SELECT 1 FROM community_likes WHERE post_id=? AND phone=?", (pid,phone))
    if cur.fetchone():
        conn.execute("DELETE FROM community_likes WHERE post_id=? AND phone=?", (pid,phone))
        conn.execute("UPDATE community_posts SET likes=likes-1 WHERE id=?", (pid,)); conn.commit(); return {"status":"unliked"}
    conn.execute("INSERT INTO community_likes VALUES (?,?)", (pid,phone))
    conn.execute("UPDATE community_posts SET likes=likes+1 WHERE id=?", (pid,)); conn.commit(); return {"status":"liked"}

@app.post("/api/community/repost")
async def repost(req: Request):
    d = await req.json()
    try: pid = int(d.get("post_id",0))
    except Exception: return {"status":"error"}
    conn.execute("UPDATE community_posts SET reposts=reposts+1 WHERE id=?", (pid,)); conn.commit(); return {"status":"ok"}

@app.get("/api/community/comments/{pid}")
def get_comments(pid: int):
    cur = conn.cursor(); cur.execute("SELECT author,text,created FROM community_comments WHERE post_id=? ORDER BY id ASC", (pid,))
    return [{"author":r[0],"text":r[1],"created":r[2]} for r in cur.fetchall()]

@app.post("/api/community/comment")
async def add_comment(req: Request):
    d = await req.json()
    try: pid = int(d.get("post_id",0))
    except Exception: return {"status":"error"}
    conn.execute("INSERT INTO community_comments (post_id,author,text,created) VALUES (?,?,?,?)", (pid,clean_input(d.get("author","Customer"),30),clean_input(d.get("text",""),300),datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))); conn.commit()
    return {"status":"ok"}

@app.get("/api/community/trending")
def trending(): return []

# ============ 9. FRIENDS - ONLY 1x EACH ============
@app.post("/api/friends/follow")
def follow_friend(data: dict):
    me = data.get("phone"); target = data.get("target_phone")
    if not me or not target or me == target: return {"ok":False}
    cur = conn.cursor(); cur.execute("SELECT 1 FROM community_follows WHERE follower=? AND following=?", (me,target))
    if cur.fetchone():
        cur.execute("DELETE FROM community_follows WHERE follower=? AND following=?", (me,target)); conn.commit(); return {"ok":True,"following":False}
    cur.execute("INSERT INTO community_follows VALUES (?,?)", (me,target)); conn.commit(); return {"ok":True,"following":True}

@app.post("/api/friends/request")
def friend_request(data: dict):
    me = data.get("phone"); target = data.get("target_phone")
    if not me or not target or me == target: return {"ok":False}
    conn.execute("INSERT OR IGNORE INTO friend_requests (sender,receiver,created) VALUES (?,?,?)", (me,target,datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))); conn.commit()
    return {"ok":True,"status":"pending"}

@app.post("/api/friends/respond")
def friend_respond(data: dict):
    cur = conn.cursor()
    if data.get("action") == "accept":
        cur.execute("UPDATE friend_requests SET status='accepted' WHERE sender=? AND receiver=?", (data.get("sender"),data.get("phone")))
        cur.execute("INSERT OR IGNORE INTO community_follows VALUES (?,?)", (data.get("phone"),data.get("sender")))
        cur.execute("INSERT OR IGNORE INTO community_follows VALUES (?,?)", (data.get("sender"),data.get("phone")))
    else:
        cur.execute("UPDATE friend_requests SET status='declined' WHERE sender=? AND receiver=?", (data.get("sender"),data.get("phone")))
    conn.commit(); return {"ok":True}

@app.get("/api/friends/requests")
def friend_requests_list(phone: str = ""):
    cur = conn.cursor(); cur.execute("SELECT sender,created FROM friend_requests WHERE receiver=? AND status='pending'", (phone,))
    return [{"sender":r[0],"created":r[1]} for r in cur.fetchall()]

# ============ 10. ADMIN + CUSTOMER ============
@app.post("/api/admin/check")
async def admin_check(req: Request):
    ip = req.client.host if req.client else "unknown"
    if is_blocked(ip): return {"status":"blocked","message":"Too many tries. Wait 15 mins"}
    d = await req.json()
    if d.get("password","") == ADMIN_PASSWORD: FAILED[ip] = []; return {"status":"ok"}
    record_fail(ip); return {"status":"error","message":"Wrong password"}

@app.get("/api/admin/dashboard")
def admin_dash(password: str = ""):
    if password != ADMIN_PASSWORD: return {"error":"unauthorized"}
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*), COALESCE(SUM(total),0) FROM orders"); o = cur.fetchone()
    cur.execute("SELECT COUNT(*) FROM users"); u = cur.fetchone()
    cur.execute("SELECT COUNT(*) FROM products"); p = cur.fetchone()
    cur.execute("SELECT COUNT(*) FROM community_posts"); cp = cur.fetchone()
    cur.execute("SELECT order_no,name,phone,total,status,created, COALESCE(pay_method,'M-Pesa') FROM orders ORDER BY id DESC LIMIT 30")
    orders = [{"order_no":r[0],"name":r[1],"phone":r[2],"total":r[3],"status":r[4],"created":r[5],"pay_method":r[6]} for r in cur.fetchall()]
    cur.execute("SELECT phone,name FROM users ORDER BY id DESC LIMIT 30")
    customers = [{"phone":r[0],"name":r[1]} for r in cur.fetchall()]
    for c in customers:
        cur.execute("SELECT COUNT(*), COALESCE(SUM(total),0) FROM orders WHERE phone=?", (c["phone"],)); r = cur.fetchone(); c["orders"]=r[0]; c["spent"]=r[1]
    cur.execute("SELECT id,name,price,stock,category FROM products ORDER BY stock ASC")
    prods = [{"id":r[0],"name":r[1],"price":r[2],"stock":r[3],"category":r[4]} for r in cur.fetchall()]
    return {"total_orders":o[0],"total_sales":o[1],"total_customers":u[0],"total_products":p[0],"total_posts":cp[0],"orders":orders,"customers":customers,"products":prods}

@app.post("/api/admin/update_status")
async def upd_status(req: Request):
    d = await req.json()
    if d.get("password") != ADMIN_PASSWORD: return {"status":"error"}
    conn.execute("UPDATE orders SET status=? WHERE order_no=?", (clean_input(d.get("status",""),20),clean_input(d.get("order_no",""),20))); conn.commit(); return {"status":"ok"}

@app.post("/api/admin/add_product")
async def add_prod(req: Request):
    d = await req.json()
    if d.get("password") != ADMIN_PASSWORD: return {"status":"error"}
    cur = conn.cursor(); cur.execute("SELECT MAX(id) FROM products"); nid = (cur.fetchone()[0] or 0)+1
    conn.execute("INSERT INTO products VALUES (?,?,?,?,?,?,?)", (nid,clean_input(d.get("name",""),80),int(d.get("price",0)),clean_input(d.get("code",""),20),d.get("image","LONMA|#0A9EBB"),clean_input(d.get("category",""),20),int(d.get("stock",0)))); conn.commit(); return {"status":"ok"}

@app.post("/api/admin/delete_product")
async def del_prod(req: Request):
    d = await req.json()
    if d.get("password") != ADMIN_PASSWORD: return {"status":"error"}
    conn.execute("DELETE FROM products WHERE id=?", (int(d.get("id",0)),)); conn.commit(); return {"status":"ok"}

@app.get("/api/customer/dashboard")
def cust_dash(phone: str = ""):
    phone = clean_input(phone,15); cur = conn.cursor()
    cur.execute("SELECT name FROM users WHERE phone=?", (phone,)); u = cur.fetchone()
    cur.execute("SELECT order_no,total,status,created FROM orders WHERE phone=? ORDER BY id DESC", (phone,))
    orders = [{"order_no":r[0],"total":r[1],"status":r[2],"created":r[3]} for r in cur.fetchall()]
    total = sum(o["total"] for o in orders)
    return {"name":u[0] if u else "Customer","phone":phone,"orders":orders,"total_orders":len(orders),"total_spent":total,"points":total//100}
