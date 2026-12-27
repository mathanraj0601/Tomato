"""Local redaction of user message text, adapted from the PII project."""

import asyncio
import re

from presidio_analyzer import RecognizerResult
from presidio_analyzer.predefined_recognizers import (
    EmailRecognizer,
    InAadhaarRecognizer,
    InPanRecognizer,
    PhoneRecognizer,
)
from presidio_anonymizer import AnonymizerEngine
from presidio_anonymizer.entities import RecognizerResult as AnonymizerResult
from tldextract import TLDExtract

PII_THRESHOLDS = {
    "PHONE_NUMBER": 0.4,
    "EMAIL_ADDRESS": 0.5,
    "IN_AADHAAR": 0.3,
    "IN_PAN": 0.1,
}


class InvalidPayload(ValueError):
    """The request contains malformed or unsupported content."""


class OfflineEmailRecognizer(EmailRecognizer):
    domains = TLDExtract(
        suffix_list_urls=(),
        cache_dir=None,
    )

    def validate_result(self, pattern_text: str) -> bool:
        return bool(self.domains(pattern_text).fqdn)


recognizers = (
    PhoneRecognizer(),
    OfflineEmailRecognizer(),
    InAadhaarRecognizer(),
    InPanRecognizer(),
)
anonymizer = AnonymizerEngine()


# Protect explicitly labeled numbers even when a typo fails checksum validation.
LABELED_AADHAAR = re.compile(
    r"\baadhaar(?:\s+(?:number|no\.?))?\s*[:#-]?\s*(\d{4}[ -]?\d{4}[ -]?\d{4})\b",
    re.IGNORECASE,
)


def detect_pii(text: str) -> list[RecognizerResult]:
    results = []
    for recognizer in recognizers:
        matches = recognizer.analyze(
            text=text,
            entities=recognizer.supported_entities,
        )
        results.extend(matches)

    for match in LABELED_AADHAAR.finditer(text):
        start, end = match.span(1)
        if not any(r.entity_type == "IN_AADHAAR" and (r.start, r.end) == (start, end) for r in results):
            results.append(RecognizerResult("IN_AADHAAR", start, end, 1.0))
    return results


class PiiDetection:
    def __init__(self):
        self.detected = False


def _business_identifier(text: str, match: RecognizerResult) -> bool:
    prefix = text[max(0, match.start - 20):match.start]
    value = text[match.start:match.end]
    if match.entity_type == "PHONE_NUMBER" and re.fullmatch(r"\d{10}", value):
        return bool(re.search(r"\border\s*#\s*$", prefix, re.IGNORECASE))
    if match.entity_type == "IN_PAN":
        return bool(re.search(r"\bsku\s+$", prefix, re.IGNORECASE))
    return False


def redact_pii(text: str, *, thresholds=None, detection: PiiDetection | None = None) -> str:
    if not text:
        return text

    minimum_scores = PII_THRESHOLDS
    if thresholds is not None:
        minimum_scores = PII_THRESHOLDS | thresholds

    results = []
    for match in detect_pii(text):
        if detection is not None:
            detection.detected = True
        minimum_score = minimum_scores.get(match.entity_type, 0)
        # Ambiguous order/SKU identifiers still bypass shared caching.
        if match.score >= minimum_score and not _business_identifier(text, match):
            result = AnonymizerResult(
                entity_type=match.entity_type,
                start=match.start,
                end=match.end,
                score=match.score,
            )
            results.append(result)

    if not results:
        return text

    redacted = anonymizer.anonymize(
        text=text,
        analyzer_results=results,
    )
    return redacted.text


def _redact_part(part: object, detection) -> dict:
    if not isinstance(part, dict):
        raise InvalidPayload

    part_type = part.get("type")
    if part_type in ("image_url", "input_audio", "file"):
        return part

    text = part.get("text")
    if part_type != "text" or not isinstance(text, str):
        raise InvalidPayload

    return {**part, "text": redact_pii(text, detection=detection)}


def _redact_content(content: object, detection) -> str | list[dict]:
    if isinstance(content, str):
        return redact_pii(content, detection=detection)

    if isinstance(content, list):
        return [_redact_part(part, detection) for part in content]

    raise InvalidPayload


def _sanitize(body: dict) -> tuple[dict, bool]:
    detection = PiiDetection()
    messages = []
    for message in body["messages"]:
        if message.get("role") == "user":
            content = _redact_content(message.get("content"), detection)
            message = {**message, "content": content}
        elif not detection.detected and isinstance(message.get("content"), str):
            if detect_pii(message["content"]):
                detection.detected = True
        messages.append(message)

    sanitized = {**body, "messages": messages}
    return sanitized, detection.detected or sanitized != body


async def redact_request(body: dict) -> tuple[dict, bool]:
    """Return the sanitized request and whether PII was detected or content changed."""
    return await asyncio.to_thread(_sanitize, body)
