import os
import re
import secrets
import smtplib
import hmac
from email.message import EmailMessage
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from flask import (
    Flask, render_template, request, redirect,
    url_for, session, jsonify, flash
)
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect, generate_csrf
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.middleware.proxy_fix import ProxyFix
from authlib.integrations.flask_client import OAuth
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

secret_key = os.environ.get("SECRET_KEY")
if not secret_key:
    raise RuntimeError("請在 Render 設定 SECRET_KEY")
app.config["SECRET_KEY"] = secret_key
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

database_url = os.environ.get("DATABASE_URL", "sqlite:///drinkhelper.db")
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
elif database_url.startswith("postgresql://"):
    database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
app.config["SQLALCHEMY_DATABASE_URI"] = database_url

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("COOKIE_SECURE", "true").lower() == "true"
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=8)

db = SQLAlchemy(app)
csrf = CSRFProtect(app)
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://"
)

oauth = OAuth(app)
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET")
if GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET:
    oauth.register(
        name="google",
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        server_metadata_url=(
            "https://accounts.google.com/.well-known/openid-configuration"
        ),
        client_kwargs={"scope": "openid email profile"}
    )

# -------------------------
# 飲料菜單與計價設定
# -------------------------
MENU = {
    "青檸烏龍": 45,
    "桂花青茶": 35,
    "四季春茶": 30,
    "冷泡金萱": 40,
    "鮮橙綠茶": 55,
    "多多綠": 50,
    "葡萄柚綠": 55,
    "荔枝烏龍": 50,
    "金桔檸檬": 45,
    "百香果綠": 50,
    "蜂蜜檸檬": 45,
    "水蜜桃青茶": 50,
    "芒果綠茶": 55,
    "鳳梨青茶": 50,
    "梅子綠茶": 45,
    "草莓果茶": 55,
    "黑糖鮮奶": 60,
    "焦糖奶茶": 55,
    "芋頭鮮奶": 65,
    "珍珠奶茶": 50
}
SUGARS = ["無糖", "微糖", "少糖", "半糖", "全糖"]
ICES = ["去冰", "微冰", "少冰", "正常冰"]
SIZES = ["中杯", "大杯"]
TOPPINGS = ["無", "珍珠", "椰果", "仙草"]
MOODS = [
    "清爽解渴", "酸甜開胃", "茶香回甘",
    "濃郁香醇", "水果清新", "咀嚼口感", "想喝甜的"
]

SIZE_EXTRA = {
    "中杯": 0,
    "大杯": 10
}
TOPPING_EXTRA = {
    "無": 0,
    "珍珠": 10,
    "椰果": 10,
    "仙草": 10
}

RECOMMENDATIONS = {
    "無糖": {
        "去冰": "青檸烏龍",
        "微冰": "桂花青茶",
        "少冰": "四季春茶",
        "正常冰": "冷泡金萱"
    },
    "微糖": {
        "去冰": "鮮橙綠茶",
        "微冰": "多多綠",
        "少冰": "葡萄柚綠",
        "正常冰": "荔枝烏龍"
    },
    "少糖": {
        "去冰": "金桔檸檬",
        "微冰": "百香果綠",
        "少冰": "蜂蜜檸檬",
        "正常冰": "水蜜桃青茶"
    },
    "半糖": {
        "去冰": "芒果綠茶",
        "微冰": "鳳梨青茶",
        "少冰": "梅子綠茶",
        "正常冰": "草莓果茶"
    },
    "全糖": {
        "去冰": "黑糖鮮奶",
        "微冰": "焦糖奶茶",
        "少冰": "芋頭鮮奶",
        "正常冰": "珍珠奶茶"
    }
}

# 咀嚼口感的特別推薦規則
MOOD_OVERRIDES = {
    ("咀嚼口感", "少糖", "少冰"): "珍珠奶茶",
    ("咀嚼口感", "微糖", "少冰"): "芋頭鮮奶"
}


def utc_now():
    return datetime.now(timezone.utc)


def taiwan_now():
    return datetime.now(ZoneInfo("Asia/Taipei"))


def taiwan_today():
    return taiwan_now().strftime("%Y-%m-%d")


def get_recommendation(mood, sugar, ice):
    special = MOOD_OVERRIDES.get((mood, sugar, ice))
    if special:
        return special
    return RECOMMENDATIONS[sugar][ice]


def calculate_unit_price(drink, size="中杯", topping="無"):
    return (
        MENU[drink]
        + SIZE_EXTRA.get(size, 0)
        + TOPPING_EXTRA.get(topping, 0)
    )


# -------------------------
# 資料庫
# -------------------------
class Customer(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False)
    name = db.Column(db.String(100), default="")
    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


class OTPChallenge(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), nullable=False, index=True)
    code_hash = db.Column(db.String(255), nullable=False)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    attempts = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_no = db.Column(db.String(40), unique=True, nullable=False)
    customer_email = db.Column(db.String(255), nullable=False)
    customer_name = db.Column(db.String(100), nullable=False)
    drink = db.Column(db.String(100), nullable=False)
    price = db.Column(db.Integer, nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    size = db.Column(db.String(20), nullable=False)
    sugar = db.Column(db.String(20), nullable=False)
    ice = db.Column(db.String(20), nullable=False)
    topping = db.Column(db.String(20), nullable=False)
    note = db.Column(db.String(300), default="")
    status = db.Column(db.String(20), default="製作中")
    token_hash = db.Column(db.String(255), nullable=False)
    order_date = db.Column(db.String(10), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), default=utc_now)


def send_gmail_code(to_email, code):
    username = os.environ.get("MAIL_USERNAME")
    password = os.environ.get("MAIL_PASSWORD")
    if not username or not password:
        raise RuntimeError("尚未設定 Gmail 寄件帳號或應用程式密碼")
    message = EmailMessage()
    message["Subject"] = "DrinkHelper 電子郵件驗證碼"
    message["From"] = username
    message["To"] = to_email
    message.set_content(
        f"""您好：
您的 DrinkHelper 登入驗證碼是：
{code}
此驗證碼 5 分鐘內有效，請勿提供給其他人。
如果不是您本人操作，請忽略此郵件。
"""
    )
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as server:
        server.login(username, password)
        server.send_message(message)


def current_customer():
    email = session.get("customer_email")
    if not email:
        return None
    return Customer.query.filter_by(email=email).first()


def admin_required():
    return bool(session.get("admin_logged_in"))


@app.context_processor
def inject_csrf():
    return {"csrf_token": generate_csrf}


@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response


# -------------------------
# 顧客首頁與登入
# -------------------------
@app.route("/")
def index():
    customer = current_customer()
    return render_template(
        "index.html",
        menu=MENU,
        sugars=SUGARS,
        ices=ICES,
        sizes=SIZES,
        toppings=TOPPINGS,
        moods=MOODS,
        customer=customer
    )


@app.route("/auth/google")
@limiter.limit("10 per minute")
def google_login():
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        flash("Google 登入尚未設定，請稍後再試。", "error")
        return redirect(url_for("index"))
    redirect_uri = url_for("google_callback", _external=True)
    return oauth.google.authorize_redirect(redirect_uri)


@app.route("/auth/google/callback")
def google_callback():
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        flash("Google 登入設定不完整。", "error")
        return redirect(url_for("index"))
    try:
        token = oauth.google.authorize_access_token()
        user = token.get("userinfo", {})
        email = (user.get("email") or "").strip().lower()
        verified = user.get("email_verified", False)
        if not email or not verified:
            flash("Google 帳號尚未完成電子郵件驗證。", "error")
            return redirect(url_for("index"))
        customer = Customer.query.filter_by(email=email).first()
        if not customer:
            customer = Customer(email=email)
            db.session.add(customer)
        customer.name = (user.get("name") or "")[:100]
        db.session.commit()
        session.clear()
        session.permanent = True
        session["customer_email"] = email
        session["customer_name"] = customer.name
        session["auth_method"] = "google"
        return redirect(url_for("index"))
    except Exception:
        app.logger.exception("Google OAuth 登入失敗")
        flash("Google 登入失敗，請重新嘗試。", "error")
        return redirect(url_for("index"))


@app.route("/auth/send-code", methods=["POST"])
@limiter.limit("3 per 10 minutes")
def send_code():
    email = (request.form.get("email") or "").strip().lower()
    if not re.fullmatch(r"[^@\s]+@gmail\.com", email):
        flash("請輸入有效的 Gmail 地址。", "error")
        return redirect(url_for("index"))
    now = utc_now()
    OTPChallenge.query.filter(
        OTPChallenge.email == email,
        OTPChallenge.expires_at < now
    ).delete()
    code = f"{secrets.randbelow(1000000):06d}"
    challenge = OTPChallenge(
        email=email,
        code_hash=generate_password_hash(code),
        expires_at=now + timedelta(minutes=5),
        attempts=0
    )
    db.session.add(challenge)
    db.session.commit()
    try:
        send_gmail_code(email, code)
    except Exception:
        db.session.delete(challenge)
        db.session.commit()
        app.logger.exception("Gmail 驗證碼寄送失敗")
        flash("驗證碼寄送失敗，請檢查系統郵件設定。", "error")
        return redirect(url_for("index"))
    session["pending_email"] = email
    flash("驗證碼已寄出，請查看 Gmail 收件匣或垃圾郵件。", "success")
    return redirect(url_for("index"))


@app.route("/auth/verify-code", methods=["POST"])
@limiter.limit("10 per 10 minutes")
def verify_code():
    email = (request.form.get("email") or "").strip().lower()
    code = (request.form.get("code") or "").strip()
    if not re.fullmatch(r"[^@\s]+@gmail\.com", email):
        flash("Gmail 格式不正確。", "error")
        return redirect(url_for("index"))
    if not re.fullmatch(r"\d{6}", code):
        flash("請輸入 6 位數驗證碼。", "error")
        return redirect(url_for("index"))
    challenge = (
        OTPChallenge.query
        .filter_by(email=email)
        .order_by(OTPChallenge.created_at.desc())
        .first()
    )
    if not challenge:
        flash("找不到驗證碼，請重新寄送。", "error")
        return redirect(url_for("index"))
    if challenge.expires_at < utc_now():
        db.session.delete(challenge)
        db.session.commit()
        flash("驗證碼已過期，請重新寄送。", "error")
        return redirect(url_for("index"))
    if challenge.attempts >= 5:
        db.session.delete(challenge)
        db.session.commit()
        flash("錯誤次數過多，請重新取得驗證碼。", "error")
        return redirect(url_for("index"))
    challenge.attempts += 1
    if not check_password_hash(challenge.code_hash, code):
        db.session.commit()
        flash("驗證碼錯誤，請再確認。", "error")
        return redirect(url_for("index"))
    db.session.delete(challenge)
    customer = Customer.query.filter_by(email=email).first()
    if not customer:
        customer = Customer(email=email)
        db.session.add(customer)
    db.session.commit()
    session.clear()
    session.permanent = True
    session["customer_email"] = email
    session["customer_name"] = customer.name or ""
    session["auth_method"] = "gmail_code"
    flash("Gmail 驗證成功，歡迎使用 DrinkHelper！", "success")
    return redirect(url_for("index"))


@app.route("/logout")
def logout():
    session.clear()
    flash("已登出。", "success")
    return redirect(url_for("index"))


# -------------------------
# 智慧推薦
# -------------------------
@app.route("/api/recommend", methods=["POST"])
def recommend():
    data = request.get_json(silent=True) or {}
    mood = data.get("mood")
    sugar = data.get("sugar")
    ice = data.get("ice")
    if mood not in MOODS or sugar not in SUGARS or ice not in ICES:
        return jsonify({"error": "請選擇正確的口感、糖度及冰塊。"}), 400
    drink = get_recommendation(mood, sugar, ice)
    return jsonify({
        "drink": drink,
        "price": MENU[drink]
    })


# -------------------------
# 顧客訂單
# -------------------------
@app.route("/api/orders", methods=["POST"])
def create_order():
    customer = current_customer()
    if not customer:
        return jsonify({"error": "請先使用 Google 或 Gmail 驗證碼登入。"}), 401
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    drink = data.get("drink")
    quantity = data.get("quantity")
    size = data.get("size")
    sugar = data.get("sugar")
    ice = data.get("ice")
    topping = data.get("topping")
    note = (data.get("note") or "").strip()

    if not re.fullmatch(r"[A-Za-z\u4e00-\u9fff]{1,30}", name):
        return jsonify({"error": "姓名只能輸入中文或英文字母，最多 30 字。"}), 400
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        return jsonify({"error": "杯數格式錯誤。"}), 400
    if quantity < 1 or quantity > 35:
        return jsonify({"error": "線上訂單最多 35 杯，超過請電話訂購：0900-878787"}), 400
    if drink not in MENU:
        return jsonify({"error": "飲料品項不存在。"}), 400
    if size not in SIZES or sugar not in SUGARS or ice not in ICES or topping not in TOPPINGS:
        return jsonify({"error": "請確認杯型、糖度、冰塊及配料。"}), 400
    if len(note) > 300:
        return jsonify({"error": "備註最多 300 字。"}), 400

    tw_now = taiwan_now()
    order_no = "DH" + tw_now.strftime("%y%m%d") + secrets.token_hex(3).upper()
    tracking_token = secrets.token_urlsafe(24)
    unit_price = calculate_unit_price(drink, size, topping)

    order = Order(
        order_no=order_no,
        customer_email=customer.email,
        customer_name=name,
        drink=drink,
        price=unit_price,
        quantity=quantity,
        size=size,
        sugar=sugar,
        ice=ice,
        topping=topping,
        note=note,
        status="製作中",
        token_hash=generate_password_hash(tracking_token),
        order_date=tw_now.strftime("%Y-%m-%d")
    )
    db.session.add(order)
    db.session.commit()
    return jsonify({
        "message": "訂單成立！",
        "order_no": order_no,
        "tracking_token": tracking_token,
        "unit_price": unit_price,
        "total": order.price * order.quantity
    })


@app.route("/api/order-status", methods=["POST"])
def order_status():
    data = request.get_json(silent=True) or {}
    order_no = (data.get("order_no") or "").strip()
    token = (data.get("token") or "").strip()
    order = Order.query.filter_by(order_no=order_no).first()
    if not order or not token or not check_password_hash(order.token_hash, token):
        return jsonify({"error": "訂單編號或查詢密碼錯誤。"}), 404
    return jsonify({
        "order_no": order.order_no,
        "status": order.status,
        "drink": order.drink,
        "quantity": order.quantity
    })


# -------------------------
# 管理員登入與後台
# -------------------------
@app.route("/admin/login", methods=["GET", "POST"])
@limiter.limit("5 per minute")
def admin_login():
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        correct_username = os.environ.get("ADMIN_USERNAME", "")
        correct_password = os.environ.get("ADMIN_PASSWORD", "")
        if (
            correct_username
            and correct_password
            and hmac.compare_digest(username, correct_username)
            and hmac.compare_digest(password, correct_password)
        ):
            session["admin_logged_in"] = True
            session.permanent = True
            return redirect(url_for("admin"))
        flash("管理員帳號或密碼錯誤。", "error")
    return render_template("login.html")


@app.route("/admin/logout")
def admin_logout():
    session.pop("admin_logged_in", None)
    return redirect(url_for("admin_login"))


@app.route("/admin")
def admin():
    if not admin_required():
        return redirect(url_for("admin_login"))
    today = taiwan_today()
    orders = (
        Order.query
        .filter_by(order_date=today)
        .order_by(Order.created_at.desc())
        .all()
    )
    total_count = len(orders)
    making_count = sum(1 for order in orders if order.status == "製作中")
    revenue = sum(
        order.price * order.quantity
        for order in orders
        if order.status != "已取消"
    )
    return render_template(
        "admin.html",
        orders=orders,
        total_count=total_count,
        making_count=making_count,
        revenue=revenue,
        today=today
    )


@app.route("/admin/status/<int:order_id>", methods=["POST"])
def update_status(order_id):
    if not admin_required():
        return jsonify({"error": "未授權"}), 401
    order = db.session.get(Order, order_id)
    if not order:
        flash("找不到訂單。", "error")
        return redirect(url_for("admin"))
    status = request.form.get("status")
    if status not in ["製作中", "已完成", "已取消"]:
        flash("狀態不正確。", "error")
        return redirect(url_for("admin"))
    order.status = status
    db.session.commit()
    flash("訂單狀態已更新。", "success")
    return redirect(url_for("admin"))


@app.route("/admin/history")
def admin_history():
    if not admin_required():
        return redirect(url_for("admin_login"))
    selected_date = request.args.get("date", taiwan_today())
    orders = (
        Order.query
        .filter_by(order_date=selected_date)
        .order_by(Order.created_at.desc())
        .all()
    )
    revenue = sum(
        order.price * order.quantity
        for order in orders
        if order.status != "已取消"
    )
    return render_template(
        "admin.html",
        orders=orders,
        total_count=len(orders),
        making_count=sum(1 for order in orders if order.status == "製作中"),
        revenue=revenue,
        today=selected_date
    )


@app.route("/healthz")
def healthz():
    return "OK", 200


with app.app_context():
    db.create_all()

if __name__ == "__main__":
    app.run(debug=False)
