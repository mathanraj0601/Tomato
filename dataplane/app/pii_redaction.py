"""Local redaction of user message text, adapted from the PII project."""

import asyncio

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


def detect_pii(text: str) -> list[RecognizerResult]:
    results = []
    for recognizer in recognizers:
        matches = recognizer.analyze(
            text=text,
            entities=recognizer.supported_entities,
        )
        results.extend(matches)

    return results


def redact_pii(text: str, *, thresholds=None) -> str:
    if not text:
        return text

    minimum_scores = PII_THRESHOLDS
    if thresholds is not None:
        minimum_scores = PII_THRESHOLDS | thresholds

    results = []
    for match in detect_pii(text):
        minimum_score = minimum_scores.get(match.entity_type, 0)
        if match.score >= minimum_score:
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


def _redact_part(part: object) -> dict:
    if not isinstance(part, dict):
        raise InvalidPayload

    part_type = part.get("type")
    if part_type in ("image_url", "input_audio", "file"):
        return part

    text = part.get("text")
    if part_type != "text" or not isinstance(text, str):
        raise InvalidPayload

    return {**part, "text": redact_pii(text)}


def _redact_content(content: object) -> str | list[dict]:
    if isinstance(content, str):
        return redact_pii(content)

    if isinstance(content, list):
        return [_redact_part(part) for part in content]

    raise InvalidPayload


def _sanitize(body: dict) -> dict:
    messages = []
    for message in body["messages"]:
        if message.get("role") == "user":
            content = _redact_content(message.get("content"))
            message = {**message, "content": content}
        messages.append(message)

    return {**body, "messages": messages}


async def redact_request(body: dict) -> dict:
    return await asyncio.to_thread(_sanitize, body)
