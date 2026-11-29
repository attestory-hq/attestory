"""Render the iPad GPT Action schema from Attestory 0.3.2 and make test workbooks."""

import argparse
from importlib.metadata import version
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit

import xlsxwriter
import yaml

ACTION_PATH = "/v1/excel/edit-verify"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "https_origin", help="Authenticated backend, e.g. https://audit.example.org"
    )
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    url = urlsplit(args.https_origin)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
    ):
        parser.error(
            "Provide an HTTPS origin without credentials, a path, or query parameters."
        )
    if version("attestory") != "0.3.2":
        parser.error(
            'Install "attestory[server]==0.3.2" to render its matching schema.'
        )

    bundled = files("attestory").joinpath("chatgpt-action.openapi.yaml")
    schema = yaml.safe_load(bundled.read_text(encoding="utf-8"))
    operation = schema["paths"][ACTION_PATH]["post"]
    del operation["requestBody"]["content"]["multipart/form-data"]
    operation["x-openai-isConsequential"] = True
    operation["description"] = (
        "Audit the exact edited XLSX against the unchanged original, using their "
        "conversation file IDs. Disclose backend processing and obtain explicit "
        "consent before calling. Omit original_file_id only when no baseline "
        "exists. Return the workbook and receipt from openaiFileResponse."
    )
    schema["info"]["title"] = "Attestory Excel Edit and Verify"
    schema["info"]["description"] = operation["description"]
    schema["servers"] = [{"url": args.https_origin.rstrip("/")}]
    schema["paths"] = {ACTION_PATH: {"post": operation}}
    verification = schema["components"]["schemas"]["ExcelEditVerification"]
    schema["components"]["schemas"] = {"ExcelEditVerification": verification}

    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "action.openapi.yaml").write_text(
        yaml.safe_dump(schema, sort_keys=False), encoding="utf-8"
    )
    with xlsxwriter.Workbook(args.output / "Forecast.xlsx") as workbook:
        sheet = workbook.add_worksheet("Revenue")
        dollars = workbook.add_format({"num_format": "$#,##0"})
        sheet.write_row("A1", ("Month", "Revenue"))
        sheet.write_row("A2", ("February", 180_000), dollars)
        sheet.write_row("A3", ("March", 200_000), dollars)
        sheet.write("A4", "Total")
        sheet.write_formula("B4", "=SUM(B2:B3)", dollars, 380_000)


if __name__ == "__main__":
    main()
