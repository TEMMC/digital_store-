from flask import Flask, render_template, request, redirect
from flask import session, flash, send_from_directory, Response
from flask_sqlalchemy import SQLAlchemy

from werkzeug.utils import secure_filename
from werkzeug.security import (
generate_password_hash,
check_password_hash
)
from werkzeug.datastructures import FileStorage
from cryptography.fernet import Fernet

import io
import json

from supabase import create_client
from mtds_google_drive_oauth import create_google_drive_blueprint
from mtds_google_drive_storage import GoogleDriveStorage, DriveStorageError

from datetime import datetime

import os
import uuid

#=====================

#APP SETUP

#=====================

app = Flask(__name__)

app.secret_key = os.getenv(
"SECRET_KEY",
"change-this-secret-key"
)

#Allow large uploads (up to 10GB)

app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024 * 1024

#=====================

#SUPABASE STORAGE

#=====================
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

supabase = None

def supabase_enabled():
       return supabase is not None


if SUPABASE_URL and SUPABASE_KEY:
    try:
        supabase = create_client(
            SUPABASE_URL,
            SUPABASE_KEY
        )
        print("Supabase connected successfully")

    except Exception as e:
        print(
            "Supabase connection failed:",
            str(e)
        )

BUCKET_NAME = "products"

def supabase_enabled():
       return supabase is not None

#=====================

#DATABASE

#=====================

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()

# Render must never silently fall back to an ephemeral SQLite database.
# SQLite remains available for local development only.
if not DATABASE_URL:
    if os.environ.get("RENDER"):
        raise RuntimeError(
            "DATABASE_URL is required on Render. Configure the Supabase "
            "PostgreSQL connection string before deploying."
        )
    DATABASE_URL = "sqlite:///store.db"

# Use psycopg 3 explicitly for PostgreSQL and require TLS for remote databases.
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len("postgres://"):]
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len("postgresql://"):]

if DATABASE_URL.startswith("postgresql+psycopg://") and "sslmode=" not in DATABASE_URL:
    DATABASE_URL += ("&" if "?" in DATABASE_URL else "?") + "sslmode=require"

app.config["SQLALCHEMY_DATABASE_URI"] = DATABASE_URL
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
    "pool_pre_ping": True,
    "pool_recycle": 300,
}

db = SQLAlchemy(app)

# Central Google Drive OAuth for MTDS account, messaging, and product storage.
app.register_blueprint(create_google_drive_blueprint(db))
drive_storage = GoogleDriveStorage(db)

#=====================

#UPLOAD CONFIG

#=====================

UPLOAD_FOLDER = os.environ.get(
"UPLOAD_FOLDER",
os.path.join(
os.getcwd(),
"uploads"
)
)

os.makedirs(
UPLOAD_FOLDER,
exist_ok=True
)

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

print("Database dialect:", "postgresql" if DATABASE_URL.startswith("postgresql+") else "sqlite")
print("Upload Folder:", UPLOAD_FOLDER)
print("Supabase Enabled:", supabase_enabled())

#=====================

#MARKETPLACE SETTINGS

#=====================

MARKETPLACE_NAME = (
"METMC Digital Store"
)

SITE_VERSION = "2.0"

DEFAULT_CATEGORIES = [

"Apps",
"Games",
"Documents",
"Music",
"Videos",
"Ebooks",
"Scripts",
"Templates",
"Courses",
"AI Tools",
"Graphics",
"Themes",
"Plugins",
"Source Code",
"Education",
"Business",
"News"

]

#=====================

 #SUPABASE HELPERS

 #=====================

def supabase_enabled():
    return supabase is not None


def generate_filename(filename):
    return (
        f"{uuid.uuid4()}_"
        f"{secure_filename(filename)}"
    )


def public_file_url(filename):
    return (
        f"{SUPABASE_URL}"
        f"/storage/v1/object/public/"
        f"{BUCKET_NAME}/"
        f"{filename}"
    )


def upload_to_supabase(file_object):
    """
    Upload file to Supabase Storage.

    Returns:
    (filename, public_url)
    """

    if not supabase_enabled():
        return None, None

    filename = generate_filename(
        file_object.filename
    )

    try:

        supabase.storage.from_(
            BUCKET_NAME
        ).upload(
            path=filename,
            file=file_object,
            file_options={
                "content-type":
                file_object.content_type
            }
        )

        return (
            filename,
            public_file_url(filename)
        )

    except Exception as e:

        print(
            "Supabase upload error:",
            str(e)
        )

        return None, None
#=====================

#UPLOADS ROUTE

#=====================
@app.route("/uploads/<filename>")
def uploaded_file(filename):

    return send_from_directory(
        app.config["UPLOAD_FOLDER"],
        filename
    )
#=====================

#MODELS

#=====================
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), unique=True, nullable=False)
    email = db.Column(db.String(200), unique=True, nullable=False)
    phone = db.Column(db.String(50))
    password = db.Column(db.String(300), nullable=False)
    role = db.Column(db.String(20), default="buyer")

    bio = db.Column(db.Text)
    country = db.Column(db.String(100))
    profile_image = db.Column(db.String(500))
    verified = db.Column(db.Integer, default=0)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    price = db.Column(db.Numeric(12, 2), default=0)
    original_price = db.Column(db.Numeric(12, 2), default=0)
    discount_percent = db.Column(db.Integer, default=0)
    location_address = db.Column(db.String(500))
    is_free = db.Column(db.Integer, default=0)

    category = db.Column(db.String(100))
    seller = db.Column(db.String(100))

    file_path = db.Column(db.Text, nullable=False)
    image_path = db.Column(db.Text)

    supabase_file = db.Column(db.String(500))
    supabase_image = db.Column(db.String(500))

    views = db.Column(db.Integer, default=0)
    downloads = db.Column(db.Integer, default=0)

    rating = db.Column(db.Numeric(4, 2), default=0)
    rating_count = db.Column(db.Integer, default=0)

    featured = db.Column(db.Integer, default=0)
    approved = db.Column(db.Integer, default=1)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class SellerTrust(db.Model):
    __table_args__ = (db.UniqueConstraint("seller_id", "endorser_id", name="seller_trust_one_per_account"),)
    id = db.Column(db.Integer, primary_key=True)
    seller_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    endorser_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class News(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(300))
    content = db.Column(db.Text)
    image = db.Column(db.String(500))
    author = db.Column(db.String(100))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class Message(db.Model):
    """Temporary E2EE envelope only. Plaintext chat history is never stored here."""
    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.String(128), nullable=False, index=True)
    sender = db.Column(db.String(100), nullable=False)
    receiver = db.Column(db.String(100), nullable=False)
    ciphertext = db.Column(db.Text, nullable=False)
    nonce = db.Column(db.String(128), nullable=False)
    key_version = db.Column(db.Integer, nullable=False, default=1)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)
    acknowledged_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    buyer_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    status = db.Column(db.String(30), nullable=False, default="pending")
    currency = db.Column(db.String(3), nullable=False, default="USD")
    subtotal = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    total = db.Column(db.Numeric(12, 2), nullable=False, default=0)
    payment_provider = db.Column(db.String(50))
    payment_reference = db.Column(db.String(200), unique=True)
    payment_status = db.Column(db.String(30), nullable=False, default="unpaid")
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class OrderItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id"), nullable=False, index=True)
    seller_username = db.Column(db.String(100), nullable=False)
    product_name = db.Column(db.String(200), nullable=False)
    unit_price = db.Column(db.Numeric(12, 2), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    line_total = db.Column(db.Numeric(12, 2), nullable=False)


class ProductReview(db.Model):
    __table_args__ = (db.UniqueConstraint("product_id", "user_id", name="product_review_one_per_user"),)
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
    rating = db.Column(db.Integer, nullable=False)
    review = db.Column(db.Text)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100))
    title = db.Column(db.String(300))
    message = db.Column(db.Text)
    is_read = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class DownloadLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100))
    product_id = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


#=====================

#HOME

#=====================
@app.route("/")
def home():

    category = request.args.get("category")
    search = request.args.get("search")

    products = Product.query.filter_by(approved=1)

    if category:
        products = products.filter_by(category=category)

    if search:
        products = products.filter(
            Product.name.contains(search)
        )

    products = products.all()\n\n    seller_profile = User.query.filter_by(username=session.get("user")).first() if session.get("user") else None\n    creator_products = Product.query.filter_by(seller=session.get("user")).order_by(Product.created_at.desc()).all() if session.get("role") == "seller" else []\n    categories = DEFAULT_CATEGORIES

    return render_template(
        "index.html",
        products=products,\n        categories=categories,\n        creator_products=creator_products,\n        seller_profile=seller_profile
    )

#=====================
# REGISTER
#=====================

@app.route("/register", methods=["GET", "POST"])
def register():

    if request.method == "POST":

        username = request.form.get(
            "username",
            ""
        ).strip()

        email = request.form.get(
            "email",
            ""
        ).strip()

        phone = request.form.get(
            "phone",
            ""
        ).strip()

        password = request.form.get(
            "password",
            ""
        )

        role = request.form.get(
            "role",
            "buyer"
        )

        # =====================
        # VALIDATION
        # =====================

        if not username or not email or not password:
            flash("Please fill all required fields")
            return redirect("/register")

        if len(password) < 4:
            flash("Password must be at least 4 characters")
            return redirect("/register")

        # =====================
        # CHECK DUPLICATES
        # =====================

        existing_user = User.query.filter_by(
            username=username
        ).first()

        if existing_user:
            flash("Username already exists")
            return redirect("/register")

        existing_email = User.query.filter_by(
            email=email
        ).first()

        if existing_email:
            flash("Email already exists")
            return redirect("/register")

        # =====================
        # CREATE USER
        # =====================

        try:

            user = User(
                username=username,
                email=email,
                phone=phone,
                password=generate_password_hash(
                    password
                ),
                role=role
            )

            db.session.add(user)
            # Assign the server-side PostgreSQL ID before creating the Drive backup.
            db.session.flush()

            # Account records are stored in PostgreSQL and an encrypted backup is
            # required in the central account Drive before registration succeeds.
            backup_key = os.getenv("MT_CLOUD_ENCRYPTION_KEY", "").strip()
            if not backup_key:
                raise DriveStorageError("Central account backup is not configured.")

            account_record = {
                "schema_version": 1,
                "user_id": user.id,
                "username": user.username,
                "email": user.email,
                "phone": user.phone,
                "password_hash": user.password,
                "role": user.role,
                "bio": user.bio,
                "country": user.country,
                "profile_image": user.profile_image,
                "verified": user.verified,
                "created_at": user.created_at.isoformat() if user.created_at else None,
            }
            encrypted_backup = Fernet(backup_key.encode("ascii")).encrypt(
                json.dumps(account_record, separators=(",", ":")).encode("utf-8")
            )
            backup_file = FileStorage(
                stream=io.BytesIO(encrypted_backup),
                filename=f"mtds-account-{user.id}.enc",
                content_type="application/octet-stream",
            )
            drive_record = drive_storage.upload(
                "account", backup_file, "Encrypted MTDS account backup"
            )

            try:
                db.session.commit()
            except Exception:
                db.session.rollback()
                try:
                    drive_storage.delete("account", drive_record["id"])
                except DriveStorageError:
                    app.logger.warning("Could not remove an orphaned account backup from Drive.")
                raise

            flash("Account created online and securely backed up to central Google Drive.")
            return redirect("/login")

        except Exception:
            db.session.rollback()
            app.logger.exception("Online account registration or Drive backup failed")
            flash("Account was not created. The online database and central account Drive must both be available.")
            return redirect("/register")

    return render_template("register.html")


#=====================
# LOGIN
#=====================

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        username = request.form.get(
            "username",
            ""
        ).strip()

        password = request.form.get(
            "password",
            ""
        )

        if not username or not password:

            flash(
                "Please enter username and password"
            )

            return redirect("/login")

        user = User.query.filter_by(
            username=username
        ).first()

        if user and check_password_hash(
            user.password,
            password
        ):

            session["user"] = user.username
            session["role"] = user.role
            session["user_id"] = user.id

            flash("Login successful")

            return redirect("/")

        flash(
            "Invalid username or password"
        )

        return redirect("/login")

    return render_template("login.html")
#=====================

#LOGOUT

#=====================

@app.route("/logout")
def logout():

    session.clear()

    flash("Logged out")
    return redirect("/")

# =====================
# ADD PRODUCT
# =====================

@app.route("/add", methods=["GET", "POST"])
def add():
    if "user" not in session:
        return redirect("/login")
    if session.get("role") != "seller":
        return "Access denied (seller only)", 403

    if request.method == "POST":
        is_free = request.form.get("is_free") == "on"
        uploaded_file = request.files.get("product_file")
        uploaded_image = request.files.get("product_image")
        file_url = request.form.get("file_url", "").strip()
        image_url = request.form.get("image_url", "").strip()

        physical = request.form.get("physical_product") == "on"\n        if not physical and (not uploaded_file or not uploaded_file.filename) and not file_url:\n            flash("Choose a digital product file, or mark this as a physical product.")\n            return redirect("/add")
        try:
            price = float(request.form.get("price", 0) or 0)
            if price < 0:
                raise ValueError
        except ValueError:
            flash("Invalid price")
            return redirect("/add")
        price = 0 if is_free else price
        try:
            discount = int(request.form.get("discount_percent", 0) or 0)
            if discount < 0 or discount > 95:
                raise ValueError
        except ValueError:
            flash("Discount must be between 0 and 95 percent.")
            return redirect("/add")
        original_price = price
        sale_price = round(price * (100 - discount) / 100, 2) if discount else price

        uploaded_ids = []
        try:
            if uploaded_file and uploaded_file.filename:\n                stored = drive_storage.upload("products", uploaded_file, "MTDS product download")
                uploaded_ids.append(stored["id"])
                file_url = "gdrive:" + stored["id"]
            if uploaded_image and uploaded_image.filename:
                stored_image = drive_storage.upload("products", uploaded_image, "MTDS product image")
                uploaded_ids.append(stored_image["id"])
                image_url = "/drive-file/" + stored_image["id"]

            product = Product(\n                name=request.form.get("name", "").strip(),\n                description=request.form.get("description", ""),\n                price=sale_price,\n                original_price=original_price,\n                discount_percent=discount,\n                location_address=request.form.get("location_address", "").strip(),
                is_free=1 if is_free else 0,
                category=request.form.get("category"),
                seller=session["user"],
                file_path=file_url or "physical:listing",\n                image_path=image_url,
            )
            if not product.name:
                raise ValueError("Product name is required.")
            db.session.add(product)
            db.session.commit()
            flash("Product added successfully.")
            return redirect("/")
        except (DriveStorageError, ValueError) as exc:
            db.session.rollback()
            for file_id in uploaded_ids:
                try:
                    drive_storage.delete("products", file_id)
                except DriveStorageError:
                    app.logger.warning("Could not clean up an unreferenced Drive upload.")
            flash(str(exc))
            return redirect("/add")
        except Exception:
            db.session.rollback()
            app.logger.exception("Product creation failed")
            flash("Product could not be saved. Please try again.")
            return redirect("/add")

    return render_template("add.html")

@app.route("/creator")
def creator():
    if "user" not in session:
        return redirect("/login")
    if session.get("role") != "seller":
        return redirect("/")
    creator_products = Product.query.filter_by(seller=session["user"]).order_by(Product.created_at.desc()).all()
    return render_template("creator.html", creator_products=creator_products)


@app.route("/product/<int:product_id>/discount", methods=["POST"])
def update_product_discount(product_id):
    if "user" not in session:
        return redirect("/login")
    product = Product.query.get_or_404(product_id)
    if product.seller != session["user"]:
        return "Not allowed", 403
    try:
        percent = int(request.form.get("discount_percent", "0"))
        if percent < 0 or percent > 95:
            raise ValueError
        base = float(product.original_price or product.price or 0)
        if not product.discount_percent:
            base = float(product.price or 0)
        product.original_price = base
        product.discount_percent = percent
        product.price = round(base * (100 - percent) / 100, 2)
        db.session.commit()
        flash("Discount updated.")
    except ValueError:
        db.session.rollback()
        flash("Enter a discount from 0 to 95 percent.")
    return redirect(request.referrer or "/")


@app.route("/seller/<int:seller_id>/trust", methods=["POST"])
def trust_seller(seller_id):
    if "user_id" not in session:
        return redirect("/login")
    if int(session["user_id"]) == seller_id:
        flash("You cannot endorse your own seller account.")
        return redirect(request.referrer or "/")
    seller = User.query.get_or_404(seller_id)
    if seller.role != "seller":
        return "Seller not found", 404
    existing = SellerTrust.query.filter_by(seller_id=seller_id, endorser_id=session["user_id"]).first()
    if existing:
        flash("You have already given this seller your trust.")
    else:
        db.session.add(SellerTrust(seller_id=seller_id, endorser_id=session["user_id"]))
        db.session.commit()
        flash("Trust endorsement added.")
    return redirect(request.referrer or "/")


# =====================
# VIEW SINGLE PRODUCT
# =====================

@app.route("/product/<int:product_id>")
def product(product_id):

    product = Product.query.get(product_id)

    if not product:
        return "Product not found"

    product.views = (product.views or 0) + 1
    db.session.commit()

    seller_user = User.query.filter_by(username=product.seller).first()\n    trust_count = SellerTrust.query.filter_by(seller_id=seller_user.id).count() if seller_user else 0\n    already_trusted = bool(seller_user and session.get("user_id") and SellerTrust.query.filter_by(seller_id=seller_user.id, endorser_id=session["user_id"]).first())\n    return render_template("product.html", product=product, seller_user=seller_user, trust_count=trust_count, already_trusted=already_trusted)

# =====================
# DOWNLOAD PRODUCT
# =====================

@app.route("/download/<int:product_id>")
def download(product_id):
    product = Product.query.get(product_id)
    if not product:
        return "Not found", 404
    if not product.is_free:
        return "Paid product (coming soon)", 403

    product.downloads = (product.downloads or 0) + 1
    db.session.commit()

    if product.file_path.startswith("gdrive:"):
        file_id = product.file_path.split(":", 1)[1]
        try:
            remote = drive_storage.download_response("products", file_id)
            response = Response(
                remote.iter_content(chunk_size=64 * 1024),
                content_type=remote.headers.get("Content-Type", "application/octet-stream"),
                direct_passthrough=True,
            )
            response.call_on_close(remote.close)
            return response
        except DriveStorageError as exc:
            app.logger.warning("Product download unavailable: %s", str(exc))
            return "Product file is temporarily unavailable.", 503

    return redirect(product.file_path)


@app.route("/drive-file/<file_id>")
def drive_product_image(file_id):
    # Only files referenced by approved product records can be served publicly.
    reference = "/drive-file/" + file_id
    product = Product.query.filter_by(image_path=reference, approved=1).first()
    if not product:
        return "Not found", 404
    try:
        remote = drive_storage.download_response("products", file_id)
        response = Response(
            remote.iter_content(chunk_size=64 * 1024),
            content_type=remote.headers.get("Content-Type", "application/octet-stream"),
            direct_passthrough=True,
        )
        response.call_on_close(remote.close)
        return response
    except DriveStorageError:
        return "Product image is temporarily unavailable.", 503

#=====================

#DELETE PRODUCT (SELLER ONLY)

#=====================

from flask import redirect, session, flash

@app.route("/delete/<int:product_id>", methods=["POST"])
def delete(product_id):

    if "user" not in session:
        return redirect("/login")

    product = Product.query.get(product_id)

    if not product:
        return "Not found", 404

    if product.seller != session["user"]:
        return "Not allowed", 403

    # NOTE:
    # Supabase file deletion can be added here later if needed

    db.session.delete(product)
    db.session.commit()

    flash("Product deleted successfully")
    return redirect("/")

#=====================

#INIT DATABASE

#=====================

with app.app_context():\n       db.create_all()\n       # Additive compatibility migration for existing PostgreSQL installations.\n       from sqlalchemy import inspect, text\n       columns = {c["name"] for c in inspect(db.engine).get_columns("product")}\n       for name, ddl in {\n           "original_price": "NUMERIC(12, 2) DEFAULT 0",\n           "discount_percent": "INTEGER DEFAULT 0",\n           "location_address": "VARCHAR(500)",\n       }.items():\n           if name not in columns:\n               db.session.execute(text(f"ALTER TABLE product ADD COLUMN {name} {ddl}"))\n       db.session.commit()

# =====================
# DEBUG ROUTES
# =====================

@app.route("/debug")
def debug():
    return f"Products: {Product.query.count()}"


@app.route("/healthz")
def healthz():
    from sqlalchemy import text
    from flask import jsonify

    try:
        with db.engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return jsonify({"status": "ok", "database": db.engine.dialect.name}), 200
    except Exception:
        app.logger.exception("Database health check failed")
        return jsonify({"status": "unavailable"}), 503
# =====================
# RUN APP
# =====================

if __name__ == "__main__":

    port = int(
        os.environ.get(
            "PORT",
            5000
        )
    )

    app.run(
        host="0.0.0.0",
        port=port,
        debug=False
    )
    
    