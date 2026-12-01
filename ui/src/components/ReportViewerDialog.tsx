"use client";

import { AlertCircle, Clock, Download, FileText, Loader2, RotateCw } from "lucide-react";
import { useCallback, useState } from "react";

import {
    AlertDialog,
    AlertDialogAction,
    AlertDialogCancel,
    AlertDialogContent,
    AlertDialogDescription,
    AlertDialogFooter,
    AlertDialogHeader,
    AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
    Sheet,
    SheetContent,
    SheetDescription,
    SheetFooter,
    SheetHeader,
    SheetTitle,
} from "@/components/ui/sheet";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { getBackendApiUrl } from "@/lib/apiClient";
import { useAuth } from "@/lib/auth";
import logger from "@/lib/logger";

export type ReportGenerationStatus = "pending" | "processing" | "completed" | "failed" | null;

export function ReportViewerDialog() {
    const { getAccessToken } = useAuth();
    const [isOpen, setIsOpen] = useState(false);
    const [htmlContent, setHtmlContent] = useState<string | null>(null);
    const [runId, setRunId] = useState<number | null>(null);
    const [agentName, setAgentName] = useState<string | null>(null);
    const [mediaLoading, setMediaLoading] = useState(false);
    const [error, setError] = useState<string | null>(null);

    const [workflowId, setWorkflowId] = useState<number | null>(null);
    const [isRegenerating, setIsRegenerating] = useState(false);
    const [showCloseWarning, setShowCloseWarning] = useState(false);

    const openPreview = useCallback(
        async (wId: number, rId: number, initialAgentName?: string | null) => {
            setMediaLoading(true);
            setHtmlContent(null);
            setError(null);
            setWorkflowId(wId > 0 ? wId : null);
            setRunId(rId);
            setAgentName(initialAgentName || null);
            setIsOpen(true);

            try {
                const token = await getAccessToken();
                const baseUrl = getBackendApiUrl();
                const response = await fetch(
                    `${baseUrl}/api/v1/workflow/${wId}/runs/${rId}/report`,
                    {
                        headers: {
                            Authorization: `Bearer ${token}`,
                            'ngrok-skip-browser-warning': 'true',
                        },
                    }
                );

                const contentType = response.headers.get("content-type") || "";

                if (!response.ok) {
                    let errorMessage = "Failed to load report";
                    if (contentType.includes("application/json")) {
                        const err = await response.json().catch(() => null);
                        if (err?.detail) errorMessage = err.detail;
                    } else {
                        const text = await response.text().catch(() => "");
                        if (text) errorMessage = text.slice(0, 250);
                    }
                    throw new Error(errorMessage);
                }

                const responseText = await response.text();
                let data: { rendered_html?: string; agent_name?: string; workflow_name?: string; workflow_id?: number } = {};
                try {
                    data = JSON.parse(responseText);
                } catch {
                    // Raw HTML response fallback
                    setHtmlContent(responseText);
                    return;
                }

                if (data.workflow_id && data.workflow_id > 0) {
                    setWorkflowId(data.workflow_id);
                }

                if (data.rendered_html) {
                    setHtmlContent(data.rendered_html);
                } else {
                    setHtmlContent(responseText);
                }

                if (data.agent_name || data.workflow_name) {
                    setAgentName((prev) => prev || data.agent_name || data.workflow_name || null);
                }
            } catch (err) {
                logger.error(`Failed to load report for run ${rId}: ${err}`);
                setError(err instanceof Error ? err.message : "Failed to load report");
            } finally {
                setMediaLoading(false);
            }
        },
        [getAccessToken],
    );

    const openCampaignPreview = useCallback(
        async (campaignId: number, initialCampaignName?: string | null) => {
            setMediaLoading(true);
            setHtmlContent(null);
            setError(null);
            setWorkflowId(null);
            setRunId(null);
            setAgentName(initialCampaignName || null);
            setIsOpen(true);

            try {
                const token = await getAccessToken();
                const baseUrl = getBackendApiUrl();
                const response = await fetch(
                    `${baseUrl}/api/v1/campaign/${campaignId}/report/preview`,
                    {
                        headers: {
                            Authorization: `Bearer ${token}`,
                            'ngrok-skip-browser-warning': 'true',
                        },
                    }
                );

                const contentType = response.headers.get("content-type") || "";

                if (!response.ok) {
                    let errorMessage = "Failed to load campaign report";
                    if (contentType.includes("application/json")) {
                        const err = await response.json().catch(() => null);
                        if (err?.detail) errorMessage = err.detail;
                    } else {
                        const text = await response.text().catch(() => "");
                        if (text) errorMessage = text.slice(0, 250);
                    }
                    throw new Error(errorMessage);
                }

                const responseText = await response.text();
                let data: { rendered_html?: string; campaign_name?: string } = {};
                try {
                    data = JSON.parse(responseText);
                } catch {
                    // Raw HTML response fallback
                    setHtmlContent(responseText);
                    return;
                }

                if (data.rendered_html) {
                    setHtmlContent(data.rendered_html);
                } else {
                    setHtmlContent(responseText);
                }

                if (data.campaign_name) {
                    setAgentName(data.campaign_name);
                }
            } catch (err) {
                logger.error(`Failed to load campaign report for ${campaignId}: ${err}`);
                setError(err instanceof Error ? err.message : "Failed to load campaign report");
            } finally {
                setMediaLoading(false);
            }
        },
        [getAccessToken],
    );

    const handleRegenerateInDrawer = useCallback(async () => {
        if (!runId || isRegenerating) return;
        const targetWfId = workflowId || 0;

        setIsRegenerating(true);
        setError(null);
        setMediaLoading(true);

        try {
            const token = await getAccessToken();
            const baseUrl = getBackendApiUrl();

            const response = await fetch(
                `${baseUrl}/api/v1/workflow/${targetWfId}/runs/${runId}/report/regenerate`,
                {
                    method: 'POST',
                    headers: {
                        Authorization: `Bearer ${token}`,
                        'ngrok-skip-browser-warning': 'true',
                    },
                }
            );

            if (!response.ok) {
                const body = await response.json().catch(() => null);
                throw new Error(body?.detail || 'Failed to queue report regeneration');
            }

            // Poll for the updated report
            let attempts = 0;
            const maxAttempts = 20; // 40 seconds timeout
            const pollInterval = window.setInterval(async () => {
                attempts += 1;
                try {
                    const pollRes = await fetch(
                        `${baseUrl}/api/v1/workflow/${targetWfId}/runs/${runId}/report`,
                        {
                            headers: {
                                Authorization: `Bearer ${token}`,
                                'ngrok-skip-browser-warning': 'true',
                            },
                        }
                    );

                    if (pollRes.ok) {
                        const responseText = await pollRes.text();
                        let data: { rendered_html?: string } = {};
                        try {
                            data = JSON.parse(responseText);
                        } catch {
                            setHtmlContent(responseText);
                        }

                        if (data.rendered_html) {
                            setHtmlContent(data.rendered_html);
                        }
                        window.clearInterval(pollInterval);
                        setMediaLoading(false);
                        setIsRegenerating(false);
                        return;
                    }
                } catch {
                    // Keep polling
                }

                if (attempts >= maxAttempts) {
                    window.clearInterval(pollInterval);
                    setMediaLoading(false);
                    setIsRegenerating(false);
                    setError("Regeneration is taking longer than expected. Please close and re-open preview.");
                }
            }, 2000);
        } catch (err) {
            logger.error(`Failed to regenerate report: ${err}`);
            setError(err instanceof Error ? err.message : 'Failed to queue report regeneration');
            setIsRegenerating(false);
            setMediaLoading(false);
        }
    }, [runId, workflowId, isRegenerating, getAccessToken]);

    const handleSheetOpenChange = useCallback((open: boolean) => {
        if (!open && isRegenerating) {
            setShowCloseWarning(true);
            return;
        }
        setIsOpen(open);
    }, [isRegenerating]);

    const downloadPdf = useCallback(() => {
        if (!htmlContent) return;

        const win = window.open("", "_blank");
        if (!win) return;
        win.document.write(htmlContent);
        win.document.close();
        win.focus();
        win.print();
    }, [htmlContent]);

    return {
        openPreview,
        openCampaignPreview,
        dialog: (
            <>
                <Sheet open={isOpen} onOpenChange={handleSheetOpenChange}>
                    <SheetContent side="right" className="w-full sm:w-[45%] sm:max-w-[45%] flex flex-col h-full">
                        <SheetHeader className="pb-3 border-b border-border shrink-0">
                            <SheetTitle>
                                Report
                                {agentName ? ` - ${agentName}` : runId ? ` - Run #${runId}` : ""}
                            </SheetTitle>
                            <SheetDescription className="sr-only">
                                Report preview {agentName ? `for ${agentName}` : runId ? `for run #${runId}` : ""}
                            </SheetDescription>
                        </SheetHeader>

                        <div className="flex-1 min-h-0 overflow-y-auto h-full">
                            {mediaLoading && (
                                <div className="flex flex-col items-center justify-center h-full space-y-3 p-6 text-center">
                                    <Loader2 className="h-8 w-8 animate-spin text-primary" />
                                    <span className="text-sm font-medium text-muted-foreground">
                                        {isRegenerating ? "Regenerating executive report via LLM..." : "Loading report..."}
                                    </span>
                                </div>
                            )}

                            {!mediaLoading && error && (
                                <div className="flex items-center justify-center h-full text-destructive p-4 text-center">
                                    {error}
                                </div>
                            )}

                            {!mediaLoading && htmlContent && (
                                <iframe
                                    srcDoc={htmlContent}
                                    className="w-full h-full min-h-[70vh] border-0"
                                    title="Report"
                                    sandbox="allow-same-origin"
                                />
                            )}
                        </div>

                        <SheetFooter className="border-t border-border/60 bg-card/95 px-4 py-2.5 shrink-0">
                            <div className="flex items-center justify-between w-full">
                                <div>
                                    {Boolean(runId) && (
                                        <Button
                                            variant="outline"
                                            size="sm"
                                            className="h-8 text-xs px-3.5 font-semibold gap-1.5 shrink-0 cursor-pointer text-foreground hover:text-primary hover:border-primary/50 transition-colors"
                                            onClick={handleRegenerateInDrawer}
                                            disabled={isRegenerating || mediaLoading}
                                        >
                                            {isRegenerating ? (
                                                <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" />
                                            ) : (
                                                <RotateCw className="h-3.5 w-3.5 shrink-0" />
                                            )}
                                            {isRegenerating ? "Regenerating..." : "Regenerate Report"}
                                        </Button>
                                    )}
                                </div>

                                <div className="flex items-center gap-2.5">
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        className="h-8 text-xs px-4 font-medium shrink-0 cursor-pointer"
                                        onClick={() => handleSheetOpenChange(false)}
                                    >
                                        Close
                                    </Button>

                                    {htmlContent && (
                                        <Button
                                            size="sm"
                                            className="h-8 text-xs px-4 font-medium gap-1.5 shrink-0 cursor-pointer"
                                            onClick={downloadPdf}
                                        >
                                            <Download className="h-3.5 w-3.5 shrink-0" />
                                            Download PDF
                                        </Button>
                                    )}
                                </div>
                            </div>
                        </SheetFooter>
                    </SheetContent>
                </Sheet>

                <AlertDialog open={showCloseWarning} onOpenChange={setShowCloseWarning}>
                    <AlertDialogContent className="sm:max-w-md">
                        <AlertDialogHeader>
                            <AlertDialogTitle className="flex items-center gap-2 text-base">
                                <AlertCircle className="h-5 w-5 text-amber-500 shrink-0" />
                                Report Generation in Progress
                            </AlertDialogTitle>
                            <AlertDialogDescription className="text-xs leading-relaxed text-muted-foreground pt-1">
                                An executive report is currently being extracted and rendered via LLM. Closing the drawer now will let generation complete in the background. Are you sure you want to close?
                            </AlertDialogDescription>
                        </AlertDialogHeader>
                        <AlertDialogFooter className="mt-4 gap-2">
                            <AlertDialogCancel
                                className="h-8 text-xs font-medium"
                                onClick={() => setShowCloseWarning(false)}
                            >
                                Keep Drawer Open
                            </AlertDialogCancel>
                            <AlertDialogAction
                                className="h-8 text-xs font-medium"
                                onClick={() => {
                                    setShowCloseWarning(false);
                                    setIsOpen(false);
                                }}
                            >
                                Close Drawer
                            </AlertDialogAction>
                        </AlertDialogFooter>
                    </AlertDialogContent>
                </AlertDialog>
            </>
        ),
    };
}

interface ReportViewerButtonProps {
    workflowId: number;
    runId: number;
    agentName?: string | null;
    reportStatus?: ReportGenerationStatus;
    hasReport?: boolean;
    onOpenPreview: (workflowId: number, runId: number, agentName?: string | null) => void;
    onSelect?: (runId: number) => void;
    onRegenerate?: () => void;
    isRegenerating?: boolean;
}

export function ReportViewerButton({
    workflowId,
    runId,
    agentName,
    reportStatus,
    hasReport,
    onOpenPreview,
    onSelect,
    onRegenerate,
    isRegenerating = false,
}: ReportViewerButtonProps) {
    const handleOpen = () => {
        onSelect?.(runId);
        onOpenPreview(workflowId, runId, agentName);
    };

    if (reportStatus === "completed" || (!reportStatus && hasReport)) {
        return (
            <Button variant="outline" size="sm" onClick={handleOpen} className="gap-2">
                <FileText className="h-4 w-4" />
                Report Preview
            </Button>
        );
    }

    if (reportStatus === "pending") {
        return (
            <TooltipProvider>
                <Tooltip>
                    <TooltipTrigger asChild>
                        <Button variant="outline" size="icon" disabled>
                            <Clock className="h-4 w-4 text-muted-foreground" />
                        </Button>
                    </TooltipTrigger>
                    <TooltipContent>Report generation queued</TooltipContent>
                </Tooltip>
            </TooltipProvider>
        );
    }

    if (reportStatus === "processing") {
        return (
            <TooltipProvider>
                <Tooltip>
                    <TooltipTrigger asChild>
                        <Button variant="outline" size="icon" disabled>
                            <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
                        </Button>
                    </TooltipTrigger>
                    <TooltipContent>Generating report...</TooltipContent>
                </Tooltip>
            </TooltipProvider>
        );
    }

    if (reportStatus === "failed") {
        if (onRegenerate) {
            return (
                <Button
                    variant="outline"
                    size="sm"
                    onClick={onRegenerate}
                    disabled={isRegenerating}
                    className="gap-2 text-destructive hover:text-destructive"
                >
                    {isRegenerating ? <Loader2 className="h-4 w-4 animate-spin" /> : <RotateCw className="h-4 w-4" />}
                    {isRegenerating ? "Queueing..." : "Regenerate Report"}
                </Button>
            );
        }

        return (
            <TooltipProvider>
                <Tooltip>
                    <TooltipTrigger asChild>
                        <Button variant="outline" size="icon" className="text-destructive hover:text-destructive">
                            <AlertCircle className="h-4 w-4" />
                        </Button>
                    </TooltipTrigger>
                    <TooltipContent>Report generation failed</TooltipContent>
                </Tooltip>
            </TooltipProvider>
        );
    }

    return null;
}
