import os
import re
import uuid
from datetime import date, datetime, timezone
from functools import wraps

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError
from flask import Flask, jsonify, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-development-secret")
app.config["JSON_SORT_KEYS"] = False
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"

AWS_REGION = os.environ.get("AWS_REGION", "ap-south-1")
USERS_TABLE_NAME = os.environ.get("DYNAMODB_USERS_TABLE", "gocloud_users")
BOOKINGS_TABLE_NAME = os.environ.get("DYNAMODB_BOOKINGS_TABLE", "gocloud_bookings")
EMAIL_GSI_NAME = os.environ.get("DYNAMODB_EMAIL_GSI", "email-index")
USER_ID_GSI_NAME = os.environ.get("DYNAMODB_USER_ID_GSI", "user_id-index")
SNS_BOOKING_TOPIC_ARN = os.environ.get("SNS_BOOKING_TOPIC_ARN", "").strip()

dynamodb = boto3.resource("dynamodb", region_name=AWS_REGION)
users_table = dynamodb.Table(USERS_TABLE_NAME)
bookings_table = dynamodb.Table(BOOKINGS_TABLE_NAME)
sns_client = boto3.client("sns", region_name=AWS_REGION)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def valid_email(email: str) -> bool:
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email or ""))


def get_user_by_email(email: str):
    normalized_email = (email or "").strip().lower()
    if not normalized_email:
        return None
    response = users_table.query(
        IndexName=EMAIL_GSI_NAME,
        KeyConditionExpression=Key("email").eq(normalized_email),
        Limit=1,
    )
    items = response.get("Items", [])
    return items[0] if items else None


def publish_booking_notification(booking: dict) -> None:
    if not SNS_BOOKING_TOPIC_ARN:
        return
    message = (
        f"New GoCloud Trip Enquiry\n"
        f"Booking ID: {booking['booking_id']}\n"
        f"Trip: {booking['trip_name']} ({booking['place']})\n"
        f"Traveller: {booking['name']} ({booking['email']}, {booking['phone']})\n"
        f"Travellers: {booking['travellers']}\n"
        f"Dates: {booking['start_date']} to {booking['end_date']}\n"
        f"Indicative Price/Person: INR {booking['indicative_price_per_person']}\n"
        f"Status: {booking['status']}"
    )
    try:
        sns_client.publish(
            TopicArn=SNS_BOOKING_TOPIC_ARN,
            Subject=f"New Trip Enquiry: {booking['trip_name']}",
            Message=message,
        )
    except (BotoCoreError, ClientError) as exc:
        app.logger.warning("Failed to publish SNS booking notification: %s", exc)


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return jsonify({"error": "Please log in first."}), 401
        return fn(*args, **kwargs)
    return wrapper


@app.get("/")
def home():
    return render_template("index.html")


@app.post("/auth/signup")
def signup():
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not name or not valid_email(email) or len(password) < 8:
        return jsonify({
            "error": "Enter your name, a valid email, and a password with at least 8 characters."
        }), 400

    try:
        if get_user_by_email(email):
            return jsonify({"error": "An account with this email already exists."}), 409
    except (BotoCoreError, ClientError):
        app.logger.exception("DynamoDB email lookup error during signup")
        return jsonify({"error": "Database error while checking account."}), 500

    user_id = str(uuid.uuid4())
    user_item = {
        "user_id": user_id,
        "name": name,
        "email": email,
        "password_hash": generate_password_hash(password),
        "created_at": utc_now_iso(),
    }

    try:
        users_table.put_item(
            Item=user_item,
            ConditionExpression="attribute_not_exists(user_id)",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return jsonify({"error": "Could not create account. Please try again."}), 409
        app.logger.exception("DynamoDB signup error")
        return jsonify({"error": "Database error while creating account."}), 500
    except BotoCoreError:
        app.logger.exception("BotoCore error during signup")
        return jsonify({"error": "Database error while creating account."}), 500

    session.clear()
    session["user_id"] = user_id
    session["user_name"] = name
    session["user_email"] = email
    return jsonify({
        "message": "Account created successfully.",
        "user": {"name": name, "email": email},
    }), 201


@app.post("/auth/login")
def login():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not email or not password:
        return jsonify({"error": "Enter both email and password."}), 400

    try:
        user = get_user_by_email(email)
    except (BotoCoreError, ClientError):
        app.logger.exception("DynamoDB login lookup error for email=%s", email)
        return jsonify({"error": "Database error while logging in."}), 500

    password_hash = user.get("password_hash") if user else None
    if not user or not password_hash or not check_password_hash(password_hash, password):
        app.logger.info("Failed login attempt for email=%s (user_found=%s)", email, bool(user))
        return jsonify({"error": "Incorrect email or password."}), 401

    session.clear()
    session["user_id"] = user["user_id"]
    session["user_name"] = user.get("name", "")
    session["user_email"] = user["email"]
    return jsonify({
        "message": "Login successful.",
        "user": {"name": session["user_name"], "email": session["user_email"]},
    })


@app.post("/auth/logout")
def logout():
    session.clear()
    return jsonify({"message": "Logged out successfully."})


@app.get("/auth/me")
def current_user():
    if not session.get("user_id"):
        return jsonify({"user": None})
    return jsonify({
        "user": {
            "name": session.get("user_name"),
            "email": session.get("user_email"),
        }
    })


@app.post("/bookings")
def create_booking():
    data = request.get_json(silent=True) or {}
    required = ["tripName", "place", "name", "email", "phone", "travellers", "startDate", "endDate"]
    if any(not str(data.get(key, "")).strip() for key in required):
        return jsonify({"error": "Please complete all required booking fields."}), 400
    if not valid_email(str(data["email"]).strip()):
        return jsonify({"error": "Enter a valid email address."}), 400

    try:
        start = date.fromisoformat(str(data["startDate"]).strip())
        end = date.fromisoformat(str(data["endDate"]).strip())
        travellers = int(data["travellers"])
        price = int(data.get("indicativePricePerPerson", 0))
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid dates, travellers count, or package price."}), 400

    if travellers < 1:
        return jsonify({"error": "Number of travellers must be at least 1."}), 400
    if start < date.today() or end <= start or price < 0:
        return jsonify({"error": "Choose valid future travel dates and check-out after check-in."}), 400

    booking_id = str(uuid.uuid4())
    user_id = session.get("user_id")
    booking_item = {
        "booking_id": booking_id,
        "trip_name": str(data["tripName"]).strip(),
        "place": str(data["place"]).strip(),
        "indicative_price_per_person": price,
        "name": str(data["name"]).strip(),
        "email": str(data["email"]).strip().lower(),
        "phone": str(data["phone"]).strip(),
        "travellers": travellers,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "created_at": utc_now_iso(),
        "status": "Enquiry received",
    }
    if user_id:
        booking_item["user_id"] = user_id

    try:
        bookings_table.put_item(Item=booking_item)
    except (BotoCoreError, ClientError):
        app.logger.exception("DynamoDB create_booking error")
        return jsonify({"error": "Failed to save booking enquiry."}), 500

    publish_booking_notification(booking_item)

    return jsonify({
        "message": "Your trip enquiry has been received. It is not a confirmed booking yet.",
        "bookingId": booking_id,
    }), 201


@app.get("/bookings")
@login_required
def my_bookings():
    try:
        response = bookings_table.query(
            IndexName=USER_ID_GSI_NAME,
            KeyConditionExpression=Key("user_id").eq(session["user_id"]),
        )
    except (BotoCoreError, ClientError):
        app.logger.exception("DynamoDB my_bookings query error")
        return jsonify({"error": "Failed to load bookings."}), 500

    items = response.get("Items", [])
    items.sort(key=lambda row: row.get("created_at", ""), reverse=True)

    summary = [
        {
            "id": row["booking_id"],
            "trip_name": row.get("trip_name"),
            "place": row.get("place"),
            "start_date": row.get("start_date"),
            "end_date": row.get("end_date"),
            "travellers": row.get("travellers"),
            "indicative_price_per_person": row.get("indicative_price_per_person"),
            "status": row.get("status"),
            "created_at": row.get("created_at"),
        }
        for row in items
    ]
    return jsonify({"bookings": summary})


@app.get("/health")
def health():
    return jsonify({"status": "ok", "service": "GoCloud Travel API"})


if __name__ == "__main__":
    debug_mode = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=debug_mode)