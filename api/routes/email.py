from typing import Optional

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, EmailStr

from api.services.email import send_email

router = APIRouter(
    prefix="/email",
    tags=["email"],
)


class SendTestEmailRequest(BaseModel):
    to_email: str
    subject: str = "Test Email from Voice42"
    body: str = "Hello! This is a test email sent via Resend SMTP."
    html_body: Optional[str] = None
    from_email: Optional[str] = None


class SendTestEmailResponse(BaseModel):
    status: str
    message: str
    to_email: str


@router.post("/send-test", response_model=SendTestEmailResponse)
async def send_test_email(payload: SendTestEmailRequest) -> SendTestEmailResponse:
    """Send a test email using SMTP (e.g. Resend)."""
    try:
        await send_email(
            to_email=payload.to_email,
            subject=payload.subject,
            body=payload.body,
            html_body=payload.html_body,
            from_email=payload.from_email,
        )
        return SendTestEmailResponse(
            status="success",
            message=f"Test email sent successfully to {payload.to_email}",
            to_email=payload.to_email,
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send email: {str(e)}",
        )


class SendInboundCallReportRequest(BaseModel):
    workflow_run_id: int
    to_email: Optional[str] = None


class SendInboundCallReportResponse(BaseModel):
    status: str
    message: str
    workflow_run_id: int


@router.post("/send-inbound-report", response_model=SendInboundCallReportResponse)
async def send_inbound_call_report_endpoint(
    payload: SendInboundCallReportRequest,
) -> SendInboundCallReportResponse:
    """Manually dispatch an inbound call report email for a specific workflow run."""
    from api.services.inbound_call_report import send_inbound_call_report

    try:
        success = await send_inbound_call_report(
            workflow_run_id=payload.workflow_run_id,
            override_to_email=payload.to_email,
        )
        if not success:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Could not send inbound report for run {payload.workflow_run_id}. Ensure run exists, is an inbound call or recipient is specified, and SMTP is configured.",
            )
        return SendInboundCallReportResponse(
            status="success",
            message=f"Inbound call report sent for run {payload.workflow_run_id}",
            workflow_run_id=payload.workflow_run_id,
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to send inbound call report: {str(e)}",
        )

