"""Freeze a bounded, explicitly access-capable built SPA entry at app creation."""

from html.parser import HTMLParser

_CAPABILITY = "single-user-session/v1"
_GATE = '<meta name="laicai-access" content="password">'
_VOID = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_HEAD_CHILDREN = frozenset({"base", "link", "meta", "style", "title", "script", "noscript"})


class _EntryParser(HTMLParser):
    def __init__(self, document):
        super().__init__(convert_charrefs=False)
        self.document = document
        self.head_count = 0
        self.head_open = False
        self.body_started = False
        self.children = []
        self.prefix = []
        self.capabilities = 0
        self.closing = None

    def handle_starttag(self, tag, attrs):
        # HTMLParser is not the browser's HTML5 tree builder. Restrict this
        # declaration to the project's generated metadata-only head shape so
        # content cannot implicitly move a later marker into the browser body.
        if not self.head_count and tag not in {"html", "head"}:
            raise ValueError
        if self.head_open and not self.children and tag not in _HEAD_CHILDREN:
            raise ValueError
        if tag == "head":
            if self.head_count or self.body_started or self.prefix not in ([], ["html"]):
                raise ValueError
            self.head_count += 1
            self.head_open = True
            return
        if tag == "body":
            if self.head_open:
                raise ValueError
            self.body_started = True
        if tag == "meta":
            values = dict(attrs)
            if len(values) != len(attrs):
                raise ValueError
            name = values.get("name", "")
            name = name.lower() if isinstance(name, str) else ""
            if name == "laicai-access":
                raise ValueError
            if name == "laicai-access-client":
                if (
                    not self.head_open
                    or self.children
                    or self.capabilities
                    or values.get("content") != _CAPABILITY
                ):
                    raise ValueError
                self.capabilities += 1
        if self.head_open and tag not in _VOID:
            self.children.append(tag)
        elif not self.head_count and tag not in _VOID:
            self.prefix.append(tag)

    def handle_endtag(self, tag):
        if tag == "head":
            if not self.head_open or self.children:
                raise ValueError
            self.head_open = False
            line, column = self.getpos()
            # Parser positions refer to untouched source, not a lowercased copy
            # whose character count can differ (for example U+0130).
            start = 0
            for _ in range(line - 1):
                start = self.document.index("\n", start) + 1
            self.closing = start + column
        elif self.head_open and tag not in _VOID:
            if not self.children or self.children.pop() != tag:
                raise ValueError
        elif not self.head_count and tag not in _VOID:
            raise ValueError

    def handle_data(self, data):
        if data.strip() and (not self.head_count or (self.head_open and not self.children)):
            raise ValueError

    def handle_entityref(self, _name):
        if not self.head_count or (self.head_open and not self.children):
            raise ValueError

    def handle_charref(self, _name):
        if not self.head_count or (self.head_open and not self.children):
            raise ValueError

    def handle_startendtag(self, tag, attrs):
        if tag == "head":
            raise ValueError
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)


def freeze_frontend(index):
    try:
        with index.open("rb") as stream:
            raw = stream.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError
        document = raw.decode("utf-8", errors="strict")
        parser = _EntryParser(document)
        parser.feed(document)
        parser.close()
        if (
            parser.head_count != 1
            or parser.head_open
            or parser.closing is None
            or parser.capabilities != 1
        ):
            raise ValueError
        return document[: parser.closing] + _GATE + document[parser.closing :]
    except Exception:
        raise RuntimeError("ACCESS_FRONTEND_INVALID") from None
