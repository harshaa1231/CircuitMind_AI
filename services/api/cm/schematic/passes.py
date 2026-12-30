"""VLM passes A, B1, B2, C (BACKEND_SPEC.md §3.2–3.4; PROMPTS.md A/B1/B2/C). README rule 1 is binding:

The schematic file's bytes go to the model UNCHANGED (PDF as application/pdf, PNG/JPG as-is). This module
never opens, parses, renders, crops or reads text from the file. It only passes the bytes through
cm.llm.call. A test asserts the bytes sent == the file bytes, and an AST scan asserts no module in
cm/schematic imports fitz/pymupdf/pdfplumber/pdfminer/pypdf/PIL/cv2/pytesseract.
"""
from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, create_model

from cm import llm, prompts

ALLOWED_MIME = {"application/pdf", "image/png", "image/jpeg"}


def norm_refdes(r: str) -> str:
    """'$SW1' → 'SW1', ' U1 ' → 'U1'. Measured 24 Nov: Pass A read board A's SW1 as '$SW1' while B1 and B2 read 'SW1',
    so reconcile dropped B1/B2's correct answers. Applied identically to every pass."""
    return re.sub(r"^[^A-Za-z0-9]+", "", (r or "").strip())


class FS(BaseModel):
    value: Optional[str] = None
    status: Literal["known", "unknown", "not_applicable"]


class PinVis(BaseModel):
    number: str
    name: Optional[str] = None


class InvComp(BaseModel):
    refdes: str
    part: FS
    value: FS
    package: FS
    pins_visible: list[PinVis] = []
    page: Optional[int] = None
    ic_class: Literal["mcu", "fpga_cpld", "memory", "logic", "analog", "power", "interface", "other", "unknown",
                      "not_applicable"] = "not_applicable"


class Inventory(BaseModel):
    components: list[InvComp]
    net_labels_seen: list[str] = []
    power_symbols_seen: list[str] = []


class B2Member(BaseModel):
    refdes: str
    pin: str


class B2Net(BaseModel):
    name: str
    members: list[B2Member]
    status: Literal["known", "ambiguous"] = "known"


class B2Out(BaseModel):
    nets: list[B2Net]


class CAnswer(BaseModel):
    q: int
    answer: str


class COut(BaseModel):
    answers: list[CAnswer]


def b1_schema(pins: list[str]) -> type[BaseModel]:
    """B1 output schema whose `pin` field is an enum of exactly these pin numbers (string enum)."""
    PinEnum = Literal[tuple(pins)]  # type: ignore[valid-type]
    Assign = create_model("Assignment", refdes=(str, ...), pin=(PinEnum, ...), net=(str, ...),
                          status=(Literal["known", "ambiguous"], "known"), candidates=(list[str], []))
    return create_model("B1Out", assignments=(list[Assign], ...))


def _file(data: bytes, mime: str) -> tuple[bytes, str]:
    if mime not in ALLOWED_MIME:
        raise ValueError(f"unsupported schematic type {mime}")
    return (data, mime)                     # unchanged bytes, by design


def pass_a(data: bytes, mime: str, run: llm.RunAccount, **kw) -> Inventory:
    obj, _ = llm.call("A", [_file(data, mime), prompts.A_USER], Inventory, model_key="schematic", run=run,
                      system=prompts.A_SYSTEM, **kw)
    for c in obj.components:
        c.refdes = norm_refdes(c.refdes)
    return obj


def pass_b1_mcu(data, mime, run, refdes, part, package, pins: list[tuple[str, str]], nets, **kw):
    schema = b1_schema([n for n, _ in pins])
    obj, _ = llm.call("B1:mcu", [_file(data, mime), prompts.b1_mcu_user(refdes, part, package, pins, nets)], schema,
                      model_key="schematic", run=run, system=prompts.CONNECTION_RULES, **kw)
    for a in obj.assignments:
        a.refdes = norm_refdes(a.refdes)
    return obj.assignments


def pass_b1_others(data, mime, run, comps: dict[str, list[str]], nets, **kw):
    union = sorted({p for ps in comps.values() for p in ps}, key=lambda x: (len(x), x))
    schema = b1_schema(union)
    obj, _ = llm.call("B1:others", [_file(data, mime), prompts.b1_others_user(comps, nets)], schema,
                      model_key="schematic", run=run, system=prompts.CONNECTION_RULES, **kw)
    for a in obj.assignments:
        a.refdes = norm_refdes(a.refdes)
    return obj.assignments


def pass_b2(data, mime, run, nets, refdes, **kw) -> B2Out:
    obj, _ = llm.call("B2", [_file(data, mime), prompts.b2_user(nets, refdes)], B2Out, model_key="schematic",
                      run=run, system=prompts.CONNECTION_RULES, **kw)
    for n in obj.nets:
        for m in n.members:
            m.refdes = norm_refdes(m.refdes)
    return obj


def pass_c(data, mime, run, questions: list[dict], **kw) -> COut:
    obj, _ = llm.call("C", [_file(data, mime), prompts.c_user(questions)], COut, model_key="schematic", run=run,
                      system=prompts.CONNECTION_RULES, **kw)
    return obj
