import os
import json
import logging
from http.server import BaseHTTPRequestHandler

from qstash import Receiver

from api.auth import get_installation_access_token
from api.github_client import get_pr_diff, get_pr_meta, post_or_update_comment
from api.reviewer import review_diff

# Configure structured logging so every line surfaces cleanly in Vercel's log viewer
logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s [process] %(message)s"
)
logger = logging.getLogger(__name__)


def _verify_qstash_signature(body_bytes: bytes, signature: str) -> bool:
    """Verify the Upstash-Signature header using the QStash Receiver.

    QStash rotates between a current and next signing key. The SDK checks both
    automatically, so pass whichever keys are configured. If QSTASH_NEXT_SIGNING_KEY
    is not set (common during initial setup), fall back to using the current key for
    both slots — this is safe because the SDK stops as soon as one key verifies.
    """
    current_key = os.environ.get("QSTASH_CURRENT_SIGNING_KEY", "")
    next_key = os.environ.get("QSTASH_NEXT_SIGNING_KEY") or current_key

    if not current_key:
        logger.error("QSTASH_CURRENT_SIGNING_KEY is not configured.")
        return False

    try:
        receiver = Receiver(
            current_signing_key=current_key,
            next_signing_key=next_key,
        )
        # body must be passed as str; decode once here
        receiver.verify(
            body=body_bytes.decode("utf-8"),
            signature=signature,
        )
        return True
    except Exception as exc:
        logger.warning("QStash signature verification failed: %s", exc)
        return False


def _extract_pr_fields(payload: dict) -> tuple[str, int, int]:
    """Pull repo full-name, PR number, and installation ID out of the GitHub payload.

    Returns (repo, pr_number, installation_id).
    Raises ValueError with a descriptive message if any field is missing.
    """
    repo = payload.get("repository", {}).get("full_name")
    pr_number = payload.get("number")
    installation_id = payload.get("installation", {}).get("id")

    missing = [k for k, v in [("repository.full_name", repo),
                               ("number", pr_number),
                               ("installation.id", installation_id)] if not v]
    if missing:
        raise ValueError(f"Payload missing required fields: {', '.join(missing)}")

    return repo, int(pr_number), int(installation_id)


def _run_review(payload: dict) -> None:
    """Orchestrate the full review pipeline for one PR event.

    Steps:
      1. Extract repo / PR number / installation ID from payload.
      2. Mint an installation access token (cached per installation_id).
      3. Fetch diff + PR metadata from GitHub.
      4. Run the diff through the LLM reviewer.
      5. Post or update the single PR comment.
    """
    repo, pr_number, installation_id = _extract_pr_fields(payload)
    logger.info("Processing PR #%d in %s (installation %d)", pr_number, repo, installation_id)

    # Step 2 — auth
    token = get_installation_access_token(installation_id)
    if not token:
        raise RuntimeError(
            f"Failed to obtain installation token for installation {installation_id}."
        )

    # Step 3 — fetch diff & metadata
    diff = get_pr_diff(repo, pr_number, token)
    meta = get_pr_meta(repo, pr_number, token)
    logger.info(
        "Fetched diff (%d chars) and meta for PR '%s'",
        len(diff),
        meta.get("title", ""),
    )

    # Step 4 — review
    review_body = review_diff(
        diff=diff,
        pr_title=meta.get("title", ""),
        pr_body=meta.get("body", ""),
    )

    # Step 5 — post / update comment
    result = post_or_update_comment(repo, pr_number, token, review_body)
    logger.info("Comment posted/updated: %s", result.get("html_url", ""))


class handler(BaseHTTPRequestHandler):
    """Vercel serverless handler for /api/process.

    Called by QStash — never directly by GitHub. Verifies the QStash signature
    before doing any work and follows the retry-friendly error strategy:

    * Permanent failures (bad payload, missing config) → 200 so QStash stops retrying.
    * Transient failures (GitHub API 5xx, OpenAI 5xx) → 500 so QStash retries.
    """

    # ------------------------------------------------------------------ #
    #  Public entry-point                                                  #
    # ------------------------------------------------------------------ #

    def do_POST(self):
        content_length = int(self.headers.get("Content-Length", 0))
        body_bytes = self.rfile.read(content_length)

        # ── 1. Verify QStash signature ──────────────────────────────────
        # Header name may be lower-cased by Vercel's proxy layer.
        signature = (
            self.headers.get("Upstash-Signature")
            or self.headers.get("upstash-signature")
            or ""
        )

        if not _verify_qstash_signature(body_bytes, signature):
            logger.warning("Rejected request: invalid QStash signature.")
            # Return 403 — this isn't a QStash retry candidate.
            self._send_response(403, {"error": "Invalid QStash signature."})
            return

        # ── 2. Parse JSON payload ───────────────────────────────────────
        try:
            payload = json.loads(body_bytes.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            # Permanent failure — bad bytes will never parse; return 200 to stop retries.
            logger.error("Failed to parse JSON body: %s", exc)
            self._send_response(200, {"error": "Unparseable payload — skipped."})
            return

        # ── 3. Run the review pipeline ──────────────────────────────────
        try:
            _run_review(payload)
            self._send_response(200, {"message": "Review completed successfully."})

        except ValueError as exc:
            # Permanent failure — malformed payload.
            logger.error("Bad payload, skipping (no retry): %s", exc)
            self._send_response(200, {"error": str(exc)})

        except RuntimeError as exc:
            # Permanent failure — e.g. auth token could not be obtained.
            logger.error("Runtime error, skipping (no retry): %s", exc)
            self._send_response(200, {"error": str(exc)})

        except Exception as exc:
            # Potentially transient — GitHub/OpenAI network errors, rate limits, etc.
            # Return 500 so QStash will retry this job.
            logger.exception("Transient error during review (will retry): %s", exc)
            self._send_response(500, {"error": f"Transient error: {exc}"})

    def do_GET(self):
        self._send_response(200, {"status": "PR Review Agent Process Worker Operational"})

    # ------------------------------------------------------------------ #
    #  Helpers                                                             #
    # ------------------------------------------------------------------ #

    def _send_response(self, status_code: int, data: dict):
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode("utf-8"))
