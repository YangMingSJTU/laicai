"""Explicit synthetic parser inputs, not captured public-source evidence."""

import json
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta

from laicai.market.stock_distribution_query_contract import (
    ROW_FIELDS,
    request_url,
    stable_metadata,
)

START = datetime(2026, 10, 20, 9, tzinfo=UTC)


def synthetic_row(position):
    row = dict.fromkeys(ROW_FIELDS, "")
    ex = date(2026, 10, 19) - timedelta(days=position)
    row.update(
        COMPANY_CODE="600519",
        A_STOCK_CODE="600519",
        COMPANY_ABBR="贵州茅台",
        FULL_NAME="贵州茅台酒股份有限公司",
        NUM=str(position),
        A_REG_DATE=(ex - timedelta(days=1)).strftime("%Y%m%d"),
        A_DIV_DATE=ex.strftime("%Y%m%d"),
        A_BEFR_TAX_DIV="1.23450",
        A_AFTR_TAX_DIV="1.2345或0.9876",
        A_STOCK_VOL="125008.16",
        ISSUE_VOL="125008.1601",
    )
    return row


def encode(body, *, indent=None):
    return json.dumps(body, ensure_ascii=False, indent=indent).encode("utf-8")


def query_documents(total=9):
    count = (total + 4) // 5
    documents = []
    for _turn in range(2):
        for page_no in range(1, count + 1):
            first = (page_no - 1) * 5 + 1
            rows = [synthetic_row(position) for position in range(first, min(first + 5, total + 1))]
            body = stable_metadata(page_no, total)
            body["result"] = rows
            body["pageHelp"]["data"] = deepcopy(rows)
            documents.append(
                {
                    "request_url": request_url(page_no),
                    "body": encode(body),
                    "received_at": START + timedelta(seconds=len(documents) + 1),
                }
            )
    completed = START + timedelta(seconds=len(documents) + 1)
    return {
        "documents": documents,
        "started_at": START,
        "completed_at": completed,
        "now": completed,
    }


def change_page(parts, index, change):
    body = json.loads(parts["documents"][index]["body"])
    change(body)
    parts["documents"][index]["body"] = encode(body)


def change_row(parts, index, change, *, row_index=0):
    def edit(body):
        change(body["result"][row_index])
        body["pageHelp"]["data"] = deepcopy(body["result"])

    change_page(parts, index, edit)
