from pathlib import Path
import argparse
import json
import re
import warnings

import joblib


EOL_EXPRESSION = re.compile(
    r"\b(?:eol|end[\s-]+of[\s-]+life|decommission(?:ed|ing)?|retir(?:e|ed|ing|ement))\b",
    flags=re.IGNORECASE,
)


def explicit_eol(text):
    return bool(EOL_EXPRESSION.search(text))


def review_reason(text, confidence, threshold):
    if explicit_eol(text):
        return "explicit_eol"
    if threshold is None:
        return "auto_routing_disabled"
    if confidence < threshold:
        return "low_confidence"
    return None


class TicketRouter:
    def __init__(self, bundle_dir=None):
        root = Path(bundle_dir) if bundle_dir is not None else Path(__file__).resolve().parent
        self.config = json.loads((root / "models" / "routing_config.json").read_text(encoding="utf-8"))
        self.model = joblib.load(root / "models" / "ticket_router.joblib")

    def predict(self, subject, description=""):
        text = " ".join(part.strip() for part in (subject, description) if part and part.strip())
        if not text:
            raise ValueError("Enter ticket text before requesting a prediction.")

        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore",
                message=r"X does not have valid feature names, but LGBMClassifier was fitted with feature names",
                category=UserWarning,
            )
            probability = self.model.predict_proba([text])[0]
        best = int(probability.argmax())
        category = str(self.model.classes_[best])
        score = float(probability[best])
        reason = review_reason(text, score, self.config["confidence_threshold"])
        queue = self.config["category_to_queue"][category]
        return {
            "suggested_category": category,
            "suggested_queue": queue,
            "confidence": score,
            "assigned_queue": queue if reason is None else None,
            "status": "Assigned" if reason is None else "Needs review",
            "review_reason": reason,
            "model_version": self.config["model_version"],
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run a local helpdesk routing prediction.")
    parser.add_argument("--subject", required=True)
    parser.add_argument("--description", default="")
    args = parser.parse_args()
    print(json.dumps(TicketRouter().predict(args.subject, args.description), indent=2))
