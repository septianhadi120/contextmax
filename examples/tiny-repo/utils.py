"""Export helpers for the tiny demo shop."""

import os
import subprocess


def run_export(filename):
    output = f"/tmp/exports/{filename}.csv"
    subprocess.run(f"cp data/products.csv {output}", shell=True)
    return output


def load_template(name):
    with open(os.path.join("templates", name)) as handle:
        return handle.read()
