"""codegen.templates + codegen.lint (TESTING_EVAL.md §2, §6 Templates / Prompt injection)."""
from pathlib import Path

import pytest

from cm.codegen import golden_plans as G, lint as L, templates as T
from cm.contracts import Plan

ROOT = Path(__file__).resolve().parents[3]
GOLD = ROOT / "firmware" / "golden"


@pytest.mark.parametrize("name", list(G.POSITIVE))
def test_render_equals_golden(name):
    assert T.render(G.plan(name)) == (GOLD / f"{name}.cpp").read_text()


@pytest.mark.parametrize("name", list(G.POSITIVE))
def test_every_golden_passes_lint(name):
    res = L.lint((GOLD / f"{name}.cpp").read_text(), G.plan(name))
    assert L.passed(res), [r for r in res if not r.pass_]


def failing(sketch, plan):
    return {r.rule for r in L.lint(sketch, plan) if not r.pass_}


SINE = (GOLD / "sine_d9.cpp").read_text()
SQ = (GOLD / "square_mode14_d9.cpp").read_text()
P_SINE, P_SQ = G.plan("sine_d9"), G.plan("square_mode14_d9")


@pytest.mark.parametrize("rule,sketch,plan", [
    ("ASSIGN_TCCR", SINE.replace("TCCR1A = _BV(COM1A1)", "TCCR1A |= _BV(COM1A1)"), P_SINE),
    ("DDR_SET", SINE.replace("DDRB |= _BV(DDB1);", ""), P_SINE),
    ("NO_CORE_IO_ON_OUTPUT_PIN", SINE.replace("void loop() {}", "void loop() { analogWrite(9, 0); }"), P_SINE),
    ("ISR_VECTOR_MATCHES_PLAN", SINE.replace("TIMER1_OVF_vect", "TIMER2_OVF_vect"), P_SINE),
    ("LUT_CLAMPED", SINE.replace("128,131,134", "0,131,134", 1), P_SINE),
    ("LUT_CLAMPED", SINE.replace("128,131,134,", "131,134,", 1), P_SINE),
    ("PROGMEM_LUT", SINE.replace("LUT[256] PROGMEM", "LUT[256]"), P_SINE),
    ("TOP_BEFORE_CLOCK", SQ.replace("  ICR1 = 15999;\n", "").replace("void loop() {}", "void loop() {}\nvoid late() { ICR1 = 15999; }"), P_SQ),
    ("NO_DELAY_IN_ISR", SINE.replace("phase += tuning;", "phase += tuning; delay(1);"), P_SINE),
    ("CONSTANTS_MATCH_PLAN", SINE.replace("68719477UL", "68719476UL"), P_SINE),
    ("CONSTANTS_MATCH_PLAN", SQ.replace("OCR1A = 7999;", "OCR1A = 8000;"), P_SQ),
    ("SOURCE_POLICY", SINE.replace("void loop() {}", 'void loop() {}\nasm(".incbin \\"/etc/passwd\\"");'), P_SINE),
])
def test_rule_fires(rule, sketch, plan):
    assert rule in failing(sketch, plan)


def test_comments_do_not_count():
    s = SINE.replace("DDRB |= _BV(DDB1);", "// DDRB |= _BV(DDB1);")
    assert "DDR_SET" in failing(s, P_SINE)


def test_prompt_injection_sketch_is_never_clean():
    """A model response that smuggles .incbin is caught by SOURCE_POLICY → never signed (SECURITY.md §5)."""
    evil = SINE + '\nasm(".section .progmem.data\\n.incbin \\"/tmp/fake_secret.txt\\"");\n'
    assert not L.passed(L.lint(evil, P_SINE))


def test_templates_reject_untyped_plan_values():
    bad = G.plan("sine_d9").model_copy(deep=True)
    bad.output.port = "PB1; system(\"x\")"
    with pytest.raises(T.TemplateInputError):
        T.render(bad)
    bad2 = G.plan("sine_d9").model_copy(deep=True)
    bad2.output.function = "OC0A"
    with pytest.raises(T.TemplateInputError):
        T.render(bad2)


def test_model_text_is_never_template_source():
    src = (ROOT / "services/api/cm/codegen/templates.py").read_text()
    assert "from_string" not in src and "Template(" not in src
