"""Tiny demo shop API (intentionally flawed sample for ContextMax)."""

from flask import Flask, request, jsonify

import config
import db
import utils

app = Flask(__name__)
app.config["SECRET_KEY"] = config.SECRET_KEY
app.config["DEBUG"] = config.DEBUG


@app.route("/search")
def search():
    term = request.args.get("q", "")
    rows = db.search_products(term)
    return jsonify(rows)


@app.route("/export")
def export():
    filename = request.args.get("name", "report")
    path = utils.run_export(filename)
    return jsonify({"exported": path})


@app.route("/admin/users")
def admin_users():
    # TODO: add authentication before launch
    return jsonify(db.all_users())


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=config.DEBUG)
