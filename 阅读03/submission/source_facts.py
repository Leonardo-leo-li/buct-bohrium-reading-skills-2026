"""Locate comparable scientific literals without external dependencies."""

import re


_DASH = "-−–—－"
_SIGN = "+-−＋－"
_SUPERSCRIPT = "⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺"
_WIDTH = str.maketrans("０１２３４５６７８９％．，＋－［］（）＜＞＝：；", "0123456789%.,+-[]()<>=:;")
_MODIFIER = r"(?:[ \t\u00a0\u202f]+|(?=[a-zA-Zµμ°℃℉%‰％\u3400-\u9fff]))"
_LEFT = r"(?<![a-zA-Z0-9_])"
_RIGHT = r"(?![a-zA-Z0-9_])"
_DECIMAL = r"(?:\d{1,3}(?:[,，]\d{3})+(?!\d)|\d+)(?:[.．]\d+)?|[.．]\d+"
_POWER = r"(?:[eE][+−-]?\d+|[ \t]*[×⋅][ \t]*10(?:\^[{]?[+−-]?\d+[}]?|[⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+))"
_NUMBER = rf"[{re.escape(_SIGN)}]?(?:{_DECIMAL})(?:{_POWER})?"
_SUFFIX = r"(?:\^\{?[+−-]?\d+\}?|[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+|[−-]\d+|[23])?"
_UNIT_ATOM = (
    r"(?:mol|mmol|[µμu]mol|nmol|pmol|fmol|kDa|Da|mM|[µμu]M|nM|pM|M|kg|mg|[µμu]g|ng|pg|fg|g|"
    r"km|cm|mm|[µμu]m|nm|pm|Å|m|mL|ml|[µμu]L|[µμu]l|nL|dL|L|l|Hz|kHz|MHz|GHz|"
    r"ms|[µμu]s|ns|min|hr|h|s|d|rpm|r/min|CFU|IU|U|bp|kbp|kb|Mb|"
    r"µS|μS|mS|kPa|MPa|GPa|Pa|atm|bar|Torr|mmHg|eV|keV|MeV|kJ|J|W|kW|mV|V|mA|A|Ω|K|ksi|"
    r"(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?)|比特|小时|分钟|秒|摄氏度|毫米|厘米|千米|米|千克|公斤|毫克|克|微克|纳克|微米|纳米|千帕|帕|毫升|微升|升|天|周|年|倍|个百分点|"
    r"°[ \t]*[CF]|℃|℉|%|％|‰)"
)
_UNIT = rf"{_UNIT_ATOM}{_SUFFIX}(?:(?:[ \t]*[/·⋅][ \t]*|[ \t]+){_UNIT_ATOM}{_SUFFIX})*{_RIGHT}"
_RANGE = rf"{_NUMBER}(?:[ \t\u00a0\u202f]*(?:±|\+/-|[–—−~～]|(?<=\d)-(?=\d)|(?<=\d) +-[ ]+|\bto\b|至|到)[ \t\u00a0\u202f]*{_NUMBER})?"
_QUALIFIER = r"(?:<=|>=|[<>＜＞≤≥≈≃=＝~～])"
_STAT_LABEL = r"(?:[pPnNrR]|R[²2]|[pP]\s*[- ]?value|[qQ]|[tT]|[Ff]|[zZ]|[χx][²2])"
_XREF_LABELS = {
    "figure": r"(?:supplementary\s+(?:figures?|figs?\.?)|figures?|figs?\.?)",
    "table": r"(?:supplementary\s+(?:tables?)|tables?)",
    "equation": r"(?:equations?|eqs?\.?)",
    "section": r"(?:sections?|sects?\.?)",
    "scheme": r"(?:schemes?)",
    "appendix": r"(?:appendix|appendices)",
}
_XREF_CJK = {"图": "figure", "表": "table", "公式": "equation", "式": "equation", "附录": "appendix", "节": "section", "方案": "scheme", "图式": "scheme"}
_XREF_NUMBER = r"[A-Za-z]?\d+(?:[.．]\d+)*[A-Za-z]?(?:\([a-zA-Z]\))?"
_XREF_IDS = rf"(?:\({_XREF_NUMBER}\)|（{_XREF_NUMBER}）|{_XREF_NUMBER})(?:\s*[-–—−,，]\s*{_XREF_NUMBER}|\s+(?:and|to)\s+{_XREF_NUMBER})*"
_NUMERIC_CITE = r"\d+(?:[ \t]*[-–—−][ \t]*\d+)?(?:[ \t]*[,，;；][ \t]*\d+(?:[ \t]*[-–—−][ \t]*\d+)?)*"
_NAME = r"[A-ZÀ-ÖØ-Þ][\w’'.-]+"
_AUTHOR_YEAR = rf"{_NAME}(?:\s+(?:(?:et\s+al\.?)|(?:and|&)\s+{_NAME}))?(?:\s*,\s*|\s+)(?:18|19|20)\d{{2}}[a-z]?"


_PATTERNS = [
    ("code", re.compile(r"(?<!`)`+[^`\r\n]+`+(?!`)")),
    ("math", re.compile(r"\$\$[^$]+?\$\$|(?<![$\\])\$(?![$\s])(?:\\.|[^$\r\n\\])+?(?<!\s)\$(?![$\d])|\\\(.+?\\\)|\\\[.+?\\\]|\\begin\{(?P<env>equation\*?|align\*?|gather\*?|multline\*?|eqnarray\*?|displaymath)\}.*?\\end\{(?P=env)\}", re.DOTALL)),
    ("url", re.compile(r"(?:https?://|ftp://)[^\s<>()\[\]{}]+(?<![.,;:!?，。；])", re.I)),
    ("identifier", re.compile(r"\b10\.\d{4,9}/[A-Za-z\d.;:/_()\-]+(?<![.;:])|\b(?:PMID\s*:?\s*\d+|PMCID\s*:?\s*PMC\d+|ORCID\s*:?\s*\d{4}-\d{4}-\d{4}-\d{3}[\dX])\b|\b(?:NCT|GSE|SRR|SRA|PRJNA|CHEBI:|CHEMBL|GO:)\d+\b", re.I)),
    ("citation", re.compile(rf"\[{_NUMERIC_CITE}\]|［{_NUMERIC_CITE}］|【{_NUMERIC_CITE}】|\\(?:textcite|parencite|cite[tp]?)\*?(?:\[[^\]]*\])*\{{[^{{}}]+\}}|\[(?:[- ]?@[\w:.+-]+)(?:[^\]\r\n]*@[\w:.+-]+)*[^\]\r\n]*\]|(?:\(|（)(?:e\.g\.\s*,\s*)?{_AUTHOR_YEAR}(?:\s*;\s*{_AUTHOR_YEAR})*(?:\)|）)|{_NAME}\s+et\s+al\.?\s*[（(](?:18|19|20)\d{{2}}[a-z]?[）)]")),
    ("xref", re.compile(rf"\\(?:(?:auto|page|eq)?ref|label)\{{[^{{}}]+\}}|{_LEFT}(?:{'|'.join(_XREF_LABELS.values())})[\s\u00a0\u202f]*{_XREF_IDS}{_RIGHT}|(?:图式|附图|附表|公式|附录|图|表|式|方案)[ \t]*{_XREF_IDS}|(?:第[ \t]*)?{_XREF_NUMBER}[ \t]*节", re.I)),
    ("quantity", re.compile(rf"{_LEFT}{_STAT_LABEL}[ \t\u00a0\u202f]*(?:{_QUALIFIER})[ \t\u00a0\u202f]*{_RANGE}{_RIGHT}|{_LEFT}(?:{_QUALIFIER}[ \t\u00a0\u202f]*)?{_RANGE}{_MODIFIER}{_UNIT}")),
    ("citation", re.compile(r"(?<=[\w.)\u3400-\u9fff])[⁰¹²³⁴⁵⁶⁷⁸⁹]+(?:[,–−][⁰¹²³⁴⁵⁶⁷⁸⁹]+)*")),
    ("number", re.compile(rf"{_LEFT}(?:{_QUALIFIER}[ \t\u00a0\u202f]*)?{_RANGE}{_RIGHT}")),
]


def extract_facts(text):
    """Return ordered non-overlapping dicts containing kind, text, start and end."""
    protected = []
    for kind, pattern in _PATTERNS:
        matches = []
        earlier = 0
        for match in pattern.finditer(text):
            start, end = match.span()
            while earlier < len(protected) and protected[earlier]["end"] <= start:
                earlier += 1
            if earlier < len(protected) and protected[earlier]["start"] < end:
                continue
            matches.append({"kind": kind, "text": match.group(), "start": start, "end": end})
        protected = sorted(protected + matches, key=lambda item: item["start"])
    return protected


def normalize_fact(kind, text):
    """Canonicalize superficial typography while retaining sign, unit and precision."""
    if kind in {"code", "url", "identifier"}:
        return text
    value = text.translate(_WIDTH).translate(str.maketrans("−–—－", "----"))
    if kind == "xref":
        if value.startswith("\\"):
            return value
        for name, label in _XREF_LABELS.items():
            match = re.match(label, value, re.I)
            if match:
                prefix = "supplementary-" if match.group().lower().startswith("supplementary") else ""
                value = prefix + name + ":" + value[match.end():]
                break
        else:
            match = re.match(r"^(附图|附表|图式|公式|附录|图|表|式|方案)", value)
            if match:
                label = match.group()
                key = "supplementary-" + _XREF_CJK[label[1:]] if label in {"附图", "附表"} else _XREF_CJK[label]
                value = key + ":" + value[match.end():]
            elif value.endswith("节"):
                value = "section:" + value.removeprefix("第")[:-1]
        value = re.sub(r"\s+and\s+", ",", value, flags=re.I)
        value = re.sub(r"\s+to\s+", "-", value, flags=re.I)
        value = re.sub(r"(?<=:)\s*\(([^()]+)\)$", r"\1", value)
        return re.sub(r"\s+", "", value).lower()
    if kind in {"number", "quantity"}:
        value = re.sub(r"\s+to\s+|[至到]|(?<=\d)[ \t]*[~～](?=[ \t]*[+-]?\d)", "-", value)
        value = re.sub(r"^[~～]", "≈", value)
        value = re.sub(r"^([<>=~])=", lambda match: {"<": "≤", ">": "≥"}.get(match.group(1), match.group()), value)
        value = value.replace("+/-", "±").replace("μ", "µ").replace("℃", "°C").replace("℉", "°F")
        value = re.sub(r"\s*([·⋅])\s*", " ", value)
        value = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", value)
        value = re.sub(rf"([{_SUPERSCRIPT}]+)", lambda match: "^" + match.group().translate(str.maketrans(_SUPERSCRIPT, "0123456789-+")), value)
        value = re.sub(r"\^\{([+-]?\d+)\}", r"^\1", value)
        value = re.sub(r"(?<=[A-Za-zµ])-(\d+)", r"^-\1", value)
        value = re.sub(r"(?<=[a-zµ])([23])(?!\d)", r"^\1", value)
        value = re.sub(r"\s*([/=±<>≤≥≈≃])\s*", r"\1", value)
        value = re.sub(r"[\s\u00a0\u202f]+", " ", value)
        return re.sub(r"(?<=\d) ?(?=[A-Za-zµ°%‰\u3400-\u9fff])", " ", value).strip()
    if kind == "citation":
        value = value.replace("【", "[").replace("】", "]")
        value = re.sub(r"\s*([,;\[\]()-])\s*", r"\1", value)
        return re.sub(r"\s+", " ", value)
    return re.sub(r"\s+", "", value)


def detect_terms(text, terms, case_sensitive=True):
    """Match literal terms, with ASCII word boundaries where the term has Latin edges."""
    found = []
    for term in dict.fromkeys(terms):
        if not isinstance(term, str) or not term:
            continue
        left = _LEFT if re.match(r"[A-Za-z0-9_]", term) else ""
        right = _RIGHT if re.match(r"[A-Za-z0-9_]", term[-1]) else ""
        pattern = re.compile(left + re.escape(term) + right, 0 if case_sensitive else re.I)
        found.extend({"text": match.group(), "term": term, "start": match.start(), "end": match.end()} for match in pattern.finditer(text))
    selected = []
    for span in sorted(found, key=lambda item: (item["start"], -(item["end"] - item["start"]))):
        if not selected or selected[-1]["end"] <= span["start"]:
            selected.append(span)
    return selected
