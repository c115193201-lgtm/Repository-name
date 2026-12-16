import os
import secrets
import uuid
from datetime import datetime
from urllib.parse import urlencode

import requests
from flask import (
    Flask,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "").strip().lower()

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"

MENU = [
    {"id": 1, "name": "黑糖珍珠鮮奶", "price": 65, "texture": "咀嚼口感"},
    {"id": 2, "name": "椰果四季春", "price": 50, "texture": "咀嚼口感"},
    {"id": 3, "name": "芋圓紅茶拿鐵", "price": 70, "texture": "咀嚼口感"},
    {"id": 4, "name": "波霸奶茶", "price": 55, "texture": "咀嚼口感"},
    {"id": 5, "name": "仙草凍冬瓜茶", "price": 50, "texture": "咀嚼口感"},
    {"id": 6, "name": "愛玉綠茶", "price": 45, "texture": "咀嚼口感"},
    {"id": 7, "name": "布丁紅茶", "price": 60, "texture": "咀嚼口感"},
    {"id": 8, "name": "高山青茶", "price": 40, "texture": "清爽口感"},
    {"id": 9, "name": "文山包種茶", "price": 40, "texture": "清爽口感"},
    {"id": 10, "name": "茉莉香片", "price": 40, "texture": "清爽口感"},
    {"id": 11, "name": "冷泡烏龍", "price": 45, "texture": "清爽口感"},
    {"id": 12, "name": "小黃瓜薄荷綠", "price": 55, "texture": "清爽口感"},
    {"id": 13, "name": "冬瓜檸檬", "price": 50, "texture": "清爽口感"},
    {"id": 14, "name": "百香雙響炮", "price": 60, "texture": "酸甜口感"},
    {"id": 15, "name": "金桔檸檬", "price": 55, "texture": "酸甜口感"},
    {"id": 16, "name": "葡萄柚綠茶", "price": 65, "texture": "酸甜口感"},
    {"id": 17, "name": "青梅綠茶", "price": 50, "texture": "酸甜口感"},
    {"id": 18, "name": "蔓越莓果醋飲", "price": 60, "texture": "酸甜口感"},
    {"id": 19, "name": "蜜桃紅茶", "price": 55, "texture": "酸甜口感"},
    {"id": 20, "name": "鳳梨冰茶", "price": 60, "texture": "酸甜口感"},
]

# 減少 5 個，保留 5 個口感，各自對應 1 款不同飲料與建議甜度/冰塊
TEXTURE_PICKS = {
    "咀嚼口感": {"drink_ids": [1], "sweetness": "微糖", "ice": "少冰"},
    "清爽口感": {"drink_ids": [8], "sweetness": "無糖", "ice": "微冰"},
    "酸甜口感": {"drink_ids": [14], "sweetness": "微糖", "ice": "少冰"},
    "奶香濃郁": {"drink_ids": [3], "sweetness": "微糖", "ice": "少冰"},
    "茶韻回甘": {"drink_ids": [11], "sweetness": "無糖", "ice": "微冰"},
}

ADDON_PRICES = {
    "": 0,
    "珍珠(+10元)": 10,
    "椰果(+10元)": 10,
    "布丁(+10元)": 10,
    "冰淇淋(+10元)": 10,
}

VALID_STATUSES = ["製作中", "已完成", "已取消"]
ORDERS = []


def google_oauth_configured() -> bool:
    return bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)


def get_callback_uri() -> str:
    env_uri = os.environ.get("GOOGLE_REDIRECT_URI", "").strip()
    if env_uri:
        return env_uri
    return url_for("google_callback", _external=True, _scheme="https")


def get_csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(16)
    return session["csrf_token"]


def verify_csrf(token: str) -> bool:
    expected = session.get("csrf_token")
    return bool(expected and token and secrets.compare_digest(expected, token))


def is_admin() -> bool:
    user = session.get("user")
    if not user or not ADMIN_EMAIL:
        return False
    return user.get("email", "").lower() == ADMIN_EMAIL


@app.route("/")
def index():
    return render_template(
        "index.html",
        menu=MENU,
        texture_picks=TEXTURE_PICKS,
        user=session.get("user"),
        google_configured=google_oauth_configured(),
        csrf_token=get_csrf_token(),
        is_admin=is_admin(),
    )


@app.route("/auth/google")
def google_login():
    if not google_oauth_configured():
        return redirect(url_for("index", error="google_not_configured"))

    state = secrets.token_urlsafe(24)
    session["oauth_state"] = state

    params = {
        "client_id": GOOGLE_CLIENT_ID,
        "redirect_uri": get_callback_uri(),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "prompt": "select_account",
    }
    return redirect(f"{GOOGLE_AUTH_URL}?{urlencode(params)}")


@app.route("/auth/google/callback")
def google_callback():
    if not google_oauth_configured():
        return redirect(url_for("index", error="google_not_configured"))

    error = request.args.get("error")
    if error:
        return redirect(url_for("index", error=error))

    state = request.args.get("state", "")
    saved_state = session.pop("oauth_state", None)
    if not saved_state or not secrets.compare_digest(state, saved_state):
        return redirect(url_for("index", error="invalid_state"))

    code = request.args.get("code")
    if not code:
        return redirect(url_for("index", error="missing_code"))

    token_resp = requests.post(
        GOOGLE_TOKEN_URL,
        data={
            "code": code,
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "redirect_uri": get_callback_uri(),
            "grant_type": "authorization_code",
        },
        timeout=15,
    )
    if not token_resp.ok:
        return redirect(url_for("index", error="token_exchange_failed"))

    access_token = token_resp.json().get("access_token")
    if not access_token:
        return redirect(url_for("index", error="missing_access_token"))

    userinfo_resp = requests.get(
        GOOGLE_USERINFO_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15,
    )
    if not userinfo_resp.ok:
        return redirect(url_for("index", error="userinfo_failed"))

    info = userinfo_resp.json()
    email = (info.get("email") or "").strip().lower()
    if not email:
        return redirect(url_for("index", error="no_email"))

    session["user"] = {
        "email": email,
        "name": info.get("name") or email.split("@")[0],
        "picture": info.get("picture") or "",
    }
    return redirect(url_for("index"))


@app.route("/logout", methods=["POST"])
def logout():
    token = request.form.get("csrf_token", "")
    if not verify_csrf(token):
        return redirect(url_for("index", error="csrf_failed"))
    session.pop("user", None)
    return redirect(url_for("index"))


@app.route("/api/orders", methods=["GET", "POST"])
def api_orders():
    if request.method == "GET":
        user = session.get("user")
        if not user:
            return jsonify({"error": "未登入"}), 401
        if is_admin():
            return jsonify({"orders": ORDERS})
        user_orders = [o for o in ORDERS if o["user_email"] == user["email"]]
        return jsonify({"orders": user_orders})

    user = session.get("user")
    if not user:
        return jsonify({"error": "請先使用 Google 帳號登入後再點餐"}), 401

    data = request.get_json(silent=True) or request.form
    csrf = data.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
    if not verify_csrf(csrf):
        return jsonify({"error": "CSRF 驗證失敗，請重新整理頁面"}), 400

    try:
        drink_id = int(data.get("drink_id"))
        qty = int(data.get("qty", 1))
    except (TypeError, ValueError):
        return jsonify({"error": "飲品或數量格式不正確"}), 400

    drink = next((item for item in MENU if item["id"] == drink_id), None)
    if not drink or qty < 1 or qty > 35:
        return jsonify({"error": "請選擇有效飲品與數量（1～35）"}), 400

    sweetness = (data.get("sweetness") or "微糖").strip()
    ice = (data.get("ice") or "少冰").strip()
    note = (data.get("note") or "").strip()[:100]
    addon_price = ADDON_PRICES.get(note, 0)
    unit_price = drink["price"] + addon_price

    order = {
        "id": str(uuid.uuid4())[:8].upper(),
        "user_email": user["email"],
        "user_name": user["name"],
        "drink_id": drink["id"],
        "drink_name": drink["name"],
        "price": unit_price,
        "qty": qty,
        "total": unit_price * qty,
        "sweetness": sweetness,
        "ice": ice,
        "note": note,
        "status": "製作中",
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    ORDERS.insert(0, order)
    return jsonify({"order": order}), 201


@app.route("/api/orders/<order_id>/status", methods=["PATCH", "POST"])
def update_order_status(order_id):
    if not is_admin():
        return jsonify({"error": "僅限管理員操作"}), 403

    data = request.get_json(silent=True) or request.form
    csrf = data.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
    if not verify_csrf(csrf):
        return jsonify({"error": "CSRF 驗證失敗"}), 400

    new_status = (data.get("status") or "").strip()
    if new_status not in VALID_STATUSES:
        return jsonify({"error": "狀態不合法"}), 400

    order = next((o for o in ORDERS if o["id"] == order_id), None)
    if not order:
        return jsonify({"error": "找不到訂單"}), 404

    order["status"] = new_status
    return jsonify({"order": order})


@app.route("/admin")
def admin_page():
    if not session.get("user"):
        return redirect(url_for("index", error="login_required"))
    if not is_admin():
        return redirect(url_for("index", error="admin_only"))
    return render_template(
        "admin.html",
        user=session.get("user"),
        csrf_token=get_csrf_token(),
        statuses=VALID_STATUSES,
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
