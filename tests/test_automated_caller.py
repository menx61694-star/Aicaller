import base64
import json

import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

import aicaller.api.routes.exotel_stream as stream_route
from aicaller.adapters.telephony.exotel_stream import ExotelStreamAdapter
from aicaller.ai.automated_caller import (
    AutomatedCallerAction,
    AutomatedCallerDetector,
    AutomatedCallerError,
    AutomatedCallerPolicy,
    CallerKind,
    DTMFTracker,
)
from aicaller.main import app


def _auth_header(key: str, token: str) -> str:
    value = base64.b64encode(f"{key}:{token}".encode()).decode()
    return f"Basic {value}"


@pytest.mark.parametrize(
    "transcript",
    [
        "Please leave a message after the beep",
        "The person is not available to take your call, leave your message",
        "Beep ke baad sandesh chhodein",
        "बीप के बाद संदेश छोड़ें",
    ],
)
def test_detects_voicemail_and_applies_configured_action(transcript: str) -> None:
    decision = AutomatedCallerDetector().detect(transcript)
    assert decision.kind is CallerKind.VOICEMAIL
    assert decision.action is AutomatedCallerAction.LEAVE_MESSAGE
    assert decision.confidence >= 0.70


@pytest.mark.parametrize(
    "transcript",
    [
        "Press 1 for English, press 2 for Hindi",
        "Welcome to customer care, stay on the line for main menu",
        "Hindi ke liye ek dabayein",
        "हिंदी के लिए एक दबाएं",
    ],
)
def test_detects_ivr_prompts(transcript: str) -> None:
    policy = AutomatedCallerPolicy(ivr_action=AutomatedCallerAction.SEND_DTMF)
    decision = AutomatedCallerDetector(policy=policy).detect(transcript)
    assert decision.kind is CallerKind.IVR
    assert decision.action is AutomatedCallerAction.SEND_DTMF


def test_dtmf_digits_trigger_ivr_detection_and_tracker_validates_digits() -> None:
    tracker = DTMFTracker(max_digits=3)
    assert tracker.record("1") == "1"
    assert tracker.record("a") == "A"
    assert tracker.record("#") == "#"
    assert tracker.record("*") == "*"
    assert tracker.digits == ("A", "#", "*")
    assert tracker.sequence_str == "A#*"

    with pytest.raises(AutomatedCallerError, match="invalid DTMF digit"):
        tracker.record("Z")

    decision = AutomatedCallerDetector().detect(None, dtmf_digits=tracker.digits)
    assert decision.kind is CallerKind.IVR
    assert decision.dtmf_digits == ("A", "#", "*")


def test_detects_spam_without_overriding_urgency_or_human_request() -> None:
    policy = AutomatedCallerPolicy(spam_action=AutomatedCallerAction.HANG_UP)
    detector = AutomatedCallerDetector(policy=policy)

    spam = detector.detect("Limited offer, you have won a prize")
    assert spam.kind is CallerKind.SPAM
    assert spam.action is AutomatedCallerAction.HANG_UP
    assert spam.requires_confirmation is True

    urgent_mixed = detector.detect("You have won a prize, wait this is an emergency")
    assert urgent_mixed.kind is CallerKind.HUMAN


def test_detects_human_and_unknown_callers() -> None:
    detector = AutomatedCallerDetector()

    human = detector.detect("Hello, I am calling to confirm our meeting tomorrow")
    assert human.kind is CallerKind.HUMAN
    assert human.action is AutomatedCallerAction.CONTINUE_AI

    unknown = detector.detect("   ")
    assert unknown.kind is CallerKind.UNKNOWN
    assert unknown.confidence == 0.0


def test_policy_rejects_invalid_thresholds_and_buffer() -> None:
    with pytest.raises(AutomatedCallerError):
        AutomatedCallerPolicy(ivr_threshold=1.5)
    with pytest.raises(AutomatedCallerError):
        AutomatedCallerPolicy(voicemail_threshold=-0.1)
    with pytest.raises(AutomatedCallerError):
        AutomatedCallerPolicy(max_dtmf_buffer=0)


def test_agentstream_closes_with_1003_on_invalid_dtmf_digit() -> None:
    stream_route.adapter = ExotelStreamAdapter("key", "token")
    client = TestClient(app)

    with client.websocket_connect(
        "/api/ws/exotel/agentstream",
        headers={"Authorization": _auth_header("key", "token")},
    ) as websocket:
        websocket.send_text(
            json.dumps(
                {
                    "event": "start",
                    "start": {
                        "stream_sid": "stream-dtmf-bad",
                        "call_sid": "call-dtmf-bad",
                        "from": "+919999999999",
                        "to": "+911111111111",
                        "media_format": {"encoding": "base64", "sample_rate": 8000},
                    },
                }
            )
        )
        websocket.send_text(
            json.dumps(
                {
                    "event": "dtmf",
                    "stream_sid": "stream-dtmf-bad",
                    "call_sid": "call-dtmf-bad",
                    "dtmf": {"digit": "X"},
                }
            )
        )
        with pytest.raises(WebSocketDisconnect) as exc_info:
            websocket.receive_text()

    assert exc_info.value.code == 1003
