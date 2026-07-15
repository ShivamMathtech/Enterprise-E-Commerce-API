from app.celery_app import celery_app


@celery_app.task(name="commerce.send_transactional_email", autoretry_for=(Exception,), retry_backoff=True, max_retries=3)
def send_transactional_email(recipient: str, template: str, context: dict) -> dict:
    """Replace with SES/SendGrid/Mailgun adapter in production."""
    return {"recipient": recipient, "template": template, "accepted": True, "context_keys": sorted(context)}


@celery_app.task(name="commerce.generate_invoice")
def generate_invoice(order_id: int) -> dict:
    """Placeholder for PDF invoice generation and object-storage upload."""
    return {"order_id": order_id, "status": "generated"}


@celery_app.task(name="commerce.scan_low_stock")
def scan_low_stock() -> dict:
    """Wire to repository/service layer for scheduled replenishment alerts."""
    return {"status": "scan_requested"}
