#!/usr/bin/env bash
# HOME GENIES — run the LOCAL DEMO website against the isolated demo database (work order 2026-12-11, Part 4 / Part 15-H).
#
#   bash backend/scripts/run_local_demo.sh seed       build (or rebuild) the demo data in hg_local_demo_test   (~1-2 min)
#   bash backend/scripts/run_local_demo.sh verify     print what is in the demo database (products per category, accounts, ...)
#   bash backend/scripts/run_local_demo.sh backend    start the API on http://127.0.0.1:8001   (terminal 1, Ctrl+C to stop)
#   bash backend/scripts/run_local_demo.sh frontend   start the website on http://localhost:3000 (terminal 2, Ctrl+C to stop)
#   bash backend/scripts/run_local_demo.sh cleanup [--apply]   list (dry run) / remove every record of the demo batch
#
# SAFETY: the database is fixed to mongodb://127.0.0.1:27018 / hg_local_demo_test (the seeder refuses anything else). Every payment,
# SMS, e-mail and storage key is set EMPTY here, so a backend/.env can never make the demo talk to a real provider: payments are the
# app's manual UPI path confirmed by a demo finance admin with a demo reference; no SMS is sent (SMS is off, so sign-up needs no code). Demo passwords are
# in backend/scripts/demo_environment.py (PW) and in the seed report (~/.cache/home-genies-demo/demo-report.json, mode 600).
# Requirements: the test MongoDB running on 127.0.0.1:27018 (docker start hg-test-mongo), the backend's Python packages
# (set PYTHON=/path/to/venv/bin/python if they are not in the default python), and `npm install` done in frontend/.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND="$(dirname "$HERE")"
FRONTEND="$(dirname "$BACKEND")/frontend"
PY="${PYTHON:-python3}"
API_PORT="${DEMO_API_PORT:-8001}"
WEB_PORT="${DEMO_WEB_PORT:-3000}"
REPORT_DIR="$HOME/.cache/home-genies-demo"

export MONGO_URL="mongodb://127.0.0.1:27018" DB_NAME="hg_local_demo_test" DEMO_BATCH_ID="local-demo"
export JWT_SECRET="local-demo-only-jwt-secret-not-for-any-real-use-0001" CRON_SECRET="local-demo-cron-secret"
export CORS_ORIGINS="http://localhost:${WEB_PORT},http://127.0.0.1:${WEB_PORT}" FRONTEND_PUBLIC_URL="http://localhost:${WEB_PORT}"
export REACT_APP_BACKEND_URL="http://127.0.0.1:${API_PORT}" SMS_TEST_ADAPTER="false" TWILIO_ENABLED="false"
for k in STRIPE_API_KEY STRIPE_WEBHOOK_SECRET RAZORPAY_KEY_ID RAZORPAY_KEY_SECRET RAZORPAY_WEBHOOK_SECRET TWILIO_ACCOUNT_SID \
         TWILIO_AUTH_TOKEN TWILIO_FROM_NUMBER EMERGENT_EMAIL_KEY EMERGENT_LLM_KEY INTEGRATION_PROXY_URL ADMIN_EMAIL ADMIN_PASSWORD \
         ADMIN_PASSWORD_HASH ADMIN_USERNAME WEBHOOK_CRON_SECRET; do
  export "$k="                                   # set but empty: load_dotenv never overrides a variable that exists
done

need_mongo() {
  "$PY" - <<'EOF' || { echo "The test MongoDB is not reachable on 127.0.0.1:27018. Start it: docker start hg-test-mongo"; exit 1; }
from pymongo import MongoClient
MongoClient("mongodb://127.0.0.1:27018", serverSelectionTimeoutMS=3000).admin.command("ping")
EOF
}

case "${1:-}" in
  seed)
    need_mongo
    mkdir -p "$REPORT_DIR" && chmod 700 "$REPORT_DIR"
    cd "$BACKEND" && DEMO_REPORT="$REPORT_DIR/demo-report.json" "$PY" scripts/demo_environment.py seed
    bash "$HERE/run_local_demo.sh" verify ;;
  verify)
    need_mongo
    "$PY" - <<'EOF'
from pymongo import MongoClient
db = MongoClient("mongodb://127.0.0.1:27018")["hg_local_demo_test"]
on_sale = {"is_active": True, "approval_status": "approved", "archived": {"$ne": True}}
demo = {"sku": {"$regex": "^DEMO-"}}
print("database          : hg_local_demo_test on 127.0.0.1:27018")
print("demo catalogue    :", db.products.count_documents(demo), "products (all demo-marked:",
      db.products.count_documents({**demo, "is_demo": True}) == db.products.count_documents(demo), ")")
for c in ("Sarees", "Fashion Products", "Makeup, Beauty & Skincare", "Household Essentials"):
    subs = sorted(db.products.distinct("subcategory", {**demo, "category": c}))
    print(f"  {c:28s}: {db.products.count_documents({**demo, 'category': c})}  ({', '.join(subs)})")
print("all products on sale:", db.products.count_documents(on_sale), "(32 demo catalogue + the vendors' own demo products)")
print("images per demo product:", sorted({len(p.get('images', [])) for p in db.products.find(demo, {'images': 1})}))
print("accounts          :", db.users.count_documents({}), " orders:", db.orders.count_documents({}),
      " commissions:", db.commissions.count_documents({}), " referral winners:", db.referral_winners.count_documents({}))
print("featured section  :", db.merch_sections.count_documents({"kind": "featured_products", "status": "published"}),
      " live promotions:", db.marketing_campaigns.count_documents({"status": "published"}))
b = db.demo_batches.find_one({}, {"_id": 0, "id": 1, "created_at": 1})
print("demo batch        :", b)
EOF
    ;;
  backend)
    need_mongo
    cd "$BACKEND" && exec "$PY" -m uvicorn server:app --host 127.0.0.1 --port "$API_PORT" ;;
  frontend)
    cd "$FRONTEND" && BROWSER=none PORT="$WEB_PORT" exec npm start ;;
  cleanup)
    need_mongo
    cd "$BACKEND" && DEMO_REPORT=/dev/null "$PY" scripts/demo_environment.py cleanup "${2:-}" ;;
  *)
    sed -n "2,9p" "$HERE/run_local_demo.sh"; exit 1 ;;
esac
