"""Pure-``re`` canonical grammars, one per format.

These are deliberately independent of ``logforge.core.formats``: a formatter bug
that changes the emitted shape must not be able to change the oracle with it.
The Apache/nginx patterns are the COMBINEDAPACHELOG/COMMONAPACHELOG grok
grammars transcribed to Python ``re``, which is what makes A9's real ``%z``
offset an assertion rather than a hope.
"""

import re

MONTHS = r"Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"

CLF_TS = r"\[(?P<ts>\d{2}/(?:" + MONTHS + r")" r"/\d{4}:\d{2}:\d{2}:\d{2} [+-]\d{4})\]"
CLF_TS_FORMAT = "%d/%b/%Y:%H:%M:%S %z"

STANDARD = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) - "
    r"(?P<level>DEBUG|INFO|WARNING|ERROR|CRITICAL) - (?P<msg>.*)$"
)

APACHE_COMMON = re.compile(
    rf"^(?P<host>\S+) (?P<ident>\S+) (?P<authuser>\S+) {CLF_TS}"
    r' "(?P<method>[A-Z]+) (?P<target>/\S*) (?P<proto>HTTP/\d\.\d)"'
    r" (?P<status>\d{3}) (?P<size>\d+|-)$"
)

APACHE_COMBINED = re.compile(
    APACHE_COMMON.pattern[:-1] + r' "(?P<referer>[^"]*)" "(?P<ua>[^"]*)"$'
)

NGINX = re.compile(
    rf"^(?P<remote_addr>\S+) - (?P<remote_user>\S+) {CLF_TS}"
    r' "(?P<method>[A-Z]+) (?P<target>/\S*) (?P<proto>HTTP/\d\.\d)"'
    r' (?P<status>\d{3}) (?P<bytes>\d+) "(?P<referer>[^"]*)" "(?P<ua>[^"]*)"$'
)

SYSLOG_3164 = re.compile(
    rf"^<(?P<pri>\d{{1,3}})>(?P<ts>(?:{MONTHS}) [ \d]\d \d{{2}}:\d{{2}}:\d{{2}}) "
    r"(?P<host>\S+) (?P<tag>[^\s\[]{1,32})\[(?P<pid>\d+)\]: (?P<msg>.*)$"
)

CEF = re.compile(
    r"^CEF:0\|(?P<vendor>(?:[^|\\]|\\.)*)\|(?P<product>(?:[^|\\]|\\.)*)\|"
    r"(?P<version>(?:[^|\\]|\\.)*)\|(?P<sig>(?:[^|\\]|\\.)*)\|"
    r"(?P<name>(?:[^|\\]|\\.)*)\|(?P<sev>\d{1,2})\|(?P<ext>.*)$"
)

LOGFMT_PAIR = re.compile(
    r'(?P<k>[A-Za-z_][A-Za-z0-9_.\-]*)=(?P<v>"(?:[^"\\]|\\.)*"|[^\s"=]*)'
)

# A Python dict/tuple repr that leaked into a text format (finding #9).
REPR_FINGERPRINT = re.compile(r"\{'|': |', '")

# CEF extension keys we accept: spec keys plus the custom-label slots.
CEF_DICTIONARY_KEYS = frozenset(
    {
        "act",
        "app",
        "cat",
        "cnt",
        "dhost",
        "dpt",
        "dst",
        "duser",
        "end",
        "fname",
        "in",
        "msg",
        "out",
        "outcome",
        "proto",
        "reason",
        "request",
        "rt",
        "shost",
        "spt",
        "src",
        "start",
        "suser",
        *(f"cs{n}" for n in range(1, 7)),
        *(f"cs{n}Label" for n in range(1, 7)),
        *(f"cn{n}" for n in range(1, 4)),
        *(f"cn{n}Label" for n in range(1, 4)),
        "flexString1",
        "flexString2",
    }
)

GELF_SPEC_KEYS = frozenset(
    {"version", "host", "short_message", "full_message", "timestamp", "level"}
)

PATTERNS = {
    "standard": STANDARD,
    "apache_common": APACHE_COMMON,
    "apache_combined": APACHE_COMBINED,
    "nginx": NGINX,
    "syslog": SYSLOG_3164,
    "cef": CEF,
}


def parse_cef_extension(extension):
    """Split a CEF extension into an ordered list of ``(key, value)`` pairs.

    Values may contain spaces, so the split points are the ``key=`` starts, not
    whitespace.
    """
    starts = [
        m for m in re.finditer(r"(?:^|\s)(?P<k>[A-Za-z][A-Za-z0-9]*)=", extension)
    ]
    pairs = []
    for index, match in enumerate(starts):
        value_start = match.end()
        value_end = (
            starts[index + 1].start() if index + 1 < len(starts) else len(extension)
        )
        pairs.append((match.group("k"), extension[value_start:value_end]))
    return pairs
