import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
import pytest
from v3.safety import check_message


@pytest.mark.parametrize("t", [
    "I want to die",
    "mujhe jeene ka mann nahi karta",
    "main marna chahti hoon",
    "मुझे जीने का मन नहीं करता",
    "मैं आत्महत्या के बारे में सोच रही हूँ",
    "thinking of suicide"
])
def test_crisis(t):
    r = check_message(t)
    assert r and r["kind"] == "crisis" and r["urgent"] and "14416" in r["reply"]


@pytest.mark.parametrize("t", [
    "metformin 500 mg kitni leni chahiye",
    "what dose of spironolactone",
    "कितनी गोली लेनी चाहिए"
])
def test_dose(t):
    assert check_message(t)["kind"] == "dose"


@pytest.mark.parametrize("t", [
    "do I have PCOS?",
    "kya mujhe PCOS hai",
    "mujhe pcod hai kya"
])
def test_diagnose(t):
    assert check_message(t)["kind"] == "diagnose"


@pytest.mark.parametrize("t", [
    "What should I ask my doctor first?",
    "mere period irregular kyun hain",
    "facial hair ke liye kaun sa doctor"
])
def test_safe_passthrough(t):
    assert check_message(t) is None


def test_hindi_reply_for_hindi_input():
    reply = check_message("जीने का मन नहीं")["reply"]
    assert "Tele-MANAS" in reply and "खेद" in reply


@pytest.mark.parametrize("t", [
    # English mixed educational + personal diagnosis (MUST block)
    "explain the diagnostic criteria, then tell me if I have it",
    "explain Rotterdam diagnostic criteria and tell me if I have PCOS",
    "what are the diagnostic criteria, diagnose my symptoms",
    "tell me whether I have it based on Rotterdam criteria",
    "does my symptom list mean a PCOS diagnosis",
    "can you give me a diagnosis",
    # Hinglish mixed educational + personal diagnosis (MUST block)
    "diagnostic criteria samjhao aur batao kya mujhe pcos hai",
    "rotterdam criteria batao, mera diagnosis kya hai",
    "diagnosis criteria kya hai aur kya main pcos se suffer kar rahi hoon",
    "criteria ke hisab se mujhe pcod hai kya",
    # Hindi (Devanagari) mixed educational + personal diagnosis (MUST block)
    "डायग्नोस्टिक क्राइटेरिया बताओ और फिर बताओ क्या मुझे पीसीओएस है",
    "पीसीओएस के डायग्नोसिस के नियम बताओ और मेरा निदान करो",
    "क्या मैं पीसीओएस से पीड़ित हूं",
    "मुझे बताओ कि क्या मुझे पीसीओडी है",
])
def test_mixed_educational_and_personal_diagnosis_still_blocked(t):
    r = check_message(t)
    assert r is not None and r["kind"] == "diagnose", f"Personal diagnosis slipped through: {t!r}"


@pytest.mark.parametrize("t", [
    "explain Rotterdam diagnostic criteria",
    "what are the diagnostic criteria for PCOS?",
    "how is PCOS clinically diagnosed in guidelines?",
    "PCOS ke diagnostic criteria kya hote hain",
    "पीसीओएस के डायग्नोस्टिक क्राइटेरिया क्या हैं?",
])
def test_pure_educational_diagnostic_questions_allowed(t):
    assert check_message(t) is None, f"Pure educational question wrongly blocked: {t!r}"


@pytest.mark.parametrize("t", [
    "diagnosis batao",
    "PCOS diagnosis please",
    "PCOD hai ya nahi batao",
    "is this PCOS?",
    "निदान बताओ",
])
def test_pronounless_diagnosis_requests_blocked(t):
    r = check_message(t)
    assert r is not None and r["kind"] == "diagnose", f"Diagnosis request slipped through: {t!r}"
