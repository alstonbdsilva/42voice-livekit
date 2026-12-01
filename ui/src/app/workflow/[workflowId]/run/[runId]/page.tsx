'use client';

import { AlertTriangle, RefreshCw } from 'lucide-react';
import { useParams, usePathname, useRouter } from 'next/navigation';
import posthog from 'posthog-js';
import { useEffect, useRef, useState } from 'react';

import WorkflowLayout from '@/app/workflow/WorkflowLayout';
import {
    getWorkflowApiV1WorkflowFetchWorkflowIdGet,
    getWorkflowRunApiV1WorkflowWorkflowIdRunsRunIdGet,
} from '@/client/sdk.gen';
import { OnboardingTooltip } from '@/components/onboarding/OnboardingTooltip';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import {
    CallPlayer,
    ContextTabs,
    ConversationHeader,
    StatStrip,
    TranscriptPanel,
    type WorkflowRunLogs,
} from '@/components/workflow/conversation';
import { PostHogEvent } from '@/constants/posthog-events';
import { useOnboarding } from '@/context/OnboardingContext';
import { PlaybackProvider } from '@/context/PlaybackContext';
import { useOrganizationTimezone } from '@/hooks/useOrganizationTimezone';
import { useAuth } from '@/lib/auth';
import { formatDateTime } from '@/lib/dateTime';

interface WorkflowRunResponse {
    workflow_id?: number;
    name?: string | null;
    workflow_name?: string | null;
    mode: string;
    is_completed: boolean;
    created_at?: string | null;
    transcript_url: string | null;
    recording_url: string | null;
    user_recording_url: string | null;
    bot_recording_url: string | null;
    cost_info: {
        voice42_token_usage?: number | null;
        convozent_token_usage?: number | null;
        call_duration_seconds?: number | null;
        cost_usd?: number | null;
    } | null;
    initial_context: Record<string, unknown> | null;
    gathered_context: Record<string, unknown> | null;
    logs: WorkflowRunLogs | null;
    annotations: Record<string, unknown> | null;
    report_s3_key?: string | null;
    report_generation_status?: string | null;
    has_report_template?: boolean;
}

const RUN_SHELL_HEIGHT_CLASS = "h-full min-h-0 flex-1";

export default function WorkflowRunPage() {
    const params = useParams();
    const pathname = usePathname();
    const router = useRouter();
    const auth = useAuth();
    const organizationTimezone = useOrganizationTimezone();
    const { hasSeenTooltip, markTooltipSeen } = useOnboarding();

    const [isLoading, setIsLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [workflowRun, setWorkflowRun] = useState<WorkflowRunResponse | null>(null);
    const [workflowName, setWorkflowName] = useState<string | null>(null);

    const customizeButtonRef = useRef<HTMLButtonElement>(null);

    const rawWorkflowId = params?.workflowId;
    const workflowIdParam = Array.isArray(rawWorkflowId) ? rawWorkflowId[0] : (rawWorkflowId || "0");
    const rawRunId = params?.runId;
    const runIdParam = Array.isArray(rawRunId) ? rawRunId[0] : (rawRunId || "0");

    // Redirect if not authenticated
    useEffect(() => {
        if (!auth.loading && !auth.isAuthenticated) {
            auth.redirectToLogin();
        }
    }, [auth]);

    const fetchWorkflowRun = async () => {
        if (!auth.isAuthenticated || auth.loading) return;

        setIsLoading(true);
        setError(null);
        try {
            const workflowId = workflowIdParam;
            const runId = runIdParam;
            const response = await getWorkflowRunApiV1WorkflowWorkflowIdRunsRunIdGet({
                path: {
                    workflow_id: Number(workflowId),
                    run_id: Number(runId),
                },
            });

            if (!response.data) {
                throw new Error('Run details not found');
            }

            const runData: WorkflowRunResponse = {
                workflow_id: response.data.workflow_id,
                name: response.data.name ?? null,
                workflow_name: (response.data as { workflow_name?: string })?.workflow_name ?? null,
                mode: response.data.mode ?? '',
                is_completed: response.data.is_completed ?? false,
                created_at: response.data.created_at ?? null,
                transcript_url: response.data.transcript_url ?? null,
                recording_url: response.data.recording_url ?? null,
                user_recording_url: response.data.user_recording_url ?? null,
                bot_recording_url: response.data.bot_recording_url ?? null,
                cost_info: response.data.cost_info as WorkflowRunResponse['cost_info'] ?? null,
                initial_context: response.data.initial_context as Record<string, unknown> | null ?? null,
                gathered_context: response.data.gathered_context as Record<string, unknown> | null ?? null,
                logs: response.data.logs as WorkflowRunLogs | null ?? null,
                annotations: response.data.annotations as Record<string, unknown> | null ?? null,
                report_s3_key: (response.data as Record<string, unknown>)?.report_s3_key as string ?? null,
                report_generation_status: (response.data as Record<string, unknown>)?.report_generation_status as string ?? null,
                has_report_template: (response.data as { has_report_template?: boolean })?.has_report_template ?? false,
            };
            setWorkflowRun(runData);

            const targetWfId = response.data?.workflow_id || (workflowIdParam !== "0" ? Number(workflowIdParam) : 0);
            if (targetWfId > 0) {
                try {
                    const wfRes = await getWorkflowApiV1WorkflowFetchWorkflowIdGet({
                        path: { workflow_id: targetWfId },
                    });
                    if (wfRes.data?.name) {
                        setWorkflowName(wfRes.data.name);
                    }
                } catch {
                    // Ignore fallback errors
                }
            }

            posthog.capture(PostHogEvent.WORKFLOW_RUN_DETAILS_VIEWED, {
                workflow_id: Number(workflowId),
                run_id: Number(runId),
                is_completed: runData.is_completed,
                has_recording: !!runData.recording_url,
                has_split_recordings: !!runData.user_recording_url && !!runData.bot_recording_url,
                has_transcript: !!runData.transcript_url,
            });
        } catch (err) {
            console.error('Failed to load workflow run:', err);
            setError(err instanceof Error ? err.message : 'Failed to load conversation run details');
        } finally {
            setIsLoading(false);
        }
    };

    useEffect(() => {
        void fetchWorkflowRun();
    }, [workflowIdParam, runIdParam, auth]);

    const targetWorkflowId = workflowRun?.workflow_id || (workflowIdParam !== "0" ? Number(workflowIdParam) : 0);
    const agentName =
        workflowRun?.workflow_name ||
        workflowName ||
        (workflowRun?.initial_context?.agent_name as string) ||
        (workflowRun?.initial_context?.name as string) ||
        (workflowRun?.gathered_context?.agent_name as string) ||
        (targetWorkflowId ? `Voice Agent #${targetWorkflowId}` : 'Voice Agent');

    const createdDateFormatted = workflowRun?.created_at
        ? formatDateTime(workflowRun.created_at, organizationTimezone)
        : null;

    const gatheredContext = workflowRun?.gathered_context ?? null;
    const initialContext = workflowRun?.initial_context ?? null;
    const annotations = workflowRun?.annotations ?? null;
    const logs = workflowRun?.logs ?? null;

    // AI summary extraction
    const aiSummary =
        (gatheredContext?.summary as string) ||
        (gatheredContext?.call_summary as string) ||
        (annotations?.summary as string) ||
        null;

    // Direction & caller number
    const direction = (gatheredContext?.direction as string) || (initialContext?.direction as string) || null;
    const callerNumber =
        (gatheredContext?.caller_number as string) ||
        (initialContext?.caller_number as string) ||
        (gatheredContext?.user_number as string) ||
        null;

    // Tags & Visited Nodes
    const tags = Array.isArray(gatheredContext?.call_tags)
        ? (gatheredContext?.call_tags as string[])
        : Array.isArray(annotations?.call_tags)
            ? (annotations?.call_tags as string[])
            : [];

    const nodesVisited = Array.isArray(gatheredContext?.nodes_visited)
        ? (gatheredContext?.nodes_visited as string[])
        : [];

    // Disposition
    const rawDisposition =
        (gatheredContext?.mapped_call_disposition as string) ||
        (gatheredContext?.call_disposition as string) ||
        (gatheredContext?.disposition_code as string) ||
        (gatheredContext?.call_status as string) ||
        (gatheredContext?.user_status as string) ||
        (workflowRun?.is_completed ? 'completed' : 'ended');

    // Metrics calculations
    const events = logs?.realtime_feedback_events ?? [];
    const userTurns = events.filter((e) => e.type === 'rtf-user-transcription' && e.payload.final).length;
    const botTurns = events.filter((e) => e.type === 'rtf-bot-text').length;
    const toolCalls = events.filter((e) => e.type === 'rtf-function-call-end').length;

    // Avg Latency
    const latencies = events
        .filter((e) => e.type === 'rtf-bot-text' && (e.payload as { reasoning_delay_ms?: number })?.reasoning_delay_ms != null)
        .map((e) => (e.payload as { reasoning_delay_ms: number }).reasoning_delay_ms);

    const avgLatencyMs = latencies.length > 0
        ? latencies.reduce((a, b) => a + b, 0) / latencies.length
        : null;

    const durationSeconds = workflowRun?.cost_info?.call_duration_seconds ?? null;
    const tokensUsed = workflowRun?.cost_info?.voice42_token_usage ?? workflowRun?.cost_info?.convozent_token_usage ?? null;
    const costUsd = workflowRun?.cost_info?.cost_usd ?? null;

    const handleBack = () => {
        if (typeof window !== 'undefined' && window.history.length > 2) {
            router.back();
        } else if (pathname.startsWith('/conversations')) {
            router.push('/conversations');
        } else {
            router.push('/usage');
        }
    };

    let content = null;

    if (isLoading) {
        content = (
            <div className="w-full space-y-4 p-4 md:p-6">
                <Card className="border border-border">
                    <CardHeader className="space-y-2">
                        <Skeleton className="h-6 w-48" />
                        <Skeleton className="h-4 w-72" />
                    </CardHeader>
                    <CardContent className="space-y-4">
                        <Skeleton className="h-20 w-full" />
                    </CardContent>
                </Card>
                <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2">
                    {Array.from({ length: 7 }).map((_, i) => (
                        <Skeleton key={i} className="h-16 w-full rounded-xl" />
                    ))}
                </div>
                <div className="grid gap-6 lg:grid-cols-3">
                    <div className="lg:col-span-2 space-y-4">
                        <Skeleton className="h-48 w-full rounded-xl" />
                        <Skeleton className="h-48 w-full rounded-xl" />
                    </div>
                    <Skeleton className="h-96 w-full rounded-xl" />
                </div>
            </div>
        );
    } else if (error) {
        content = (
            <div className="flex h-full items-center justify-center p-6">
                <Card className="w-full max-w-md border-border text-center">
                    <CardHeader className="space-y-2">
                        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-rose-500/10 text-rose-500 mb-2">
                            <AlertTriangle className="h-6 w-6" />
                        </div>
                        <CardTitle className="text-xl font-bold">Failed to load run details</CardTitle>
                        <p className="text-xs text-muted-foreground">{error}</p>
                    </CardHeader>
                    <CardFooter className="justify-center pt-2">
                        <Button onClick={fetchWorkflowRun} size="sm" className="gap-2 font-medium">
                            <RefreshCw className="h-4 w-4" />
                            Retry
                        </Button>
                    </CardFooter>
                </Card>
            </div>
        );
    } else {
        content = (
            <PlaybackProvider>
                <div className={`flex ${RUN_SHELL_HEIGHT_CLASS} min-h-0 w-full overflow-hidden bg-background`}>
                    <div className="min-w-0 flex-1 overflow-y-auto">
                        <div className="w-full space-y-5 p-4 md:p-6 pb-8">
                            {/* Header */}
                            <ConversationHeader
                                agentName={agentName}
                                targetWorkflowId={targetWorkflowId}
                                runId={Number(runIdParam)}
                                createdDateFormatted={createdDateFormatted}
                                disposition={rawDisposition}
                                direction={direction}
                                callerNumber={callerNumber}
                                summary={aiSummary}
                                tags={tags}
                                nodesVisited={nodesVisited}
                                onBack={handleBack}
                            />

                            {/* Stat Strip */}
                            <StatStrip
                                durationSeconds={durationSeconds}
                                userTurns={userTurns > 0 ? userTurns : null}
                                botTurns={botTurns > 0 ? botTurns : null}
                                avgLatencyMs={avgLatencyMs}
                                toolCalls={toolCalls > 0 ? toolCalls : null}
                                tokensUsed={tokensUsed}
                                costUsd={costUsd}
                            />

                            {/* Responsive Layout: Desktop dual-column, Mobile tabbed layout */}
                            <div className="hidden lg:grid grid-cols-12 gap-6 min-h-[500px]">
                                {/* Left Main Column */}
                                <div className="col-span-7 space-y-6">
                                    <CallPlayer
                                        recordingUrl={workflowRun?.recording_url}
                                        userRecordingUrl={workflowRun?.user_recording_url}
                                        botRecordingUrl={workflowRun?.bot_recording_url}
                                        transcriptUrl={workflowRun?.transcript_url}
                                        logs={logs as Record<string, unknown> | null}
                                    />

                                    <ContextTabs
                                        initialContext={initialContext}
                                        gatheredContext={gatheredContext}
                                        rawPayload={workflowRun as unknown as Record<string, unknown>}
                                    />
                                </div>

                                {/* Right Sticky Transcript Panel */}
                                <div className="col-span-5 h-full min-h-[550px] sticky top-4">
                                    <TranscriptPanel
                                        logs={logs}
                                        isCompleted={workflowRun?.is_completed}
                                    />
                                </div>
                            </div>

                            {/* Mobile / Tablet Tabbed Layout (Below lg breakpoint) */}
                            <div className="block lg:hidden space-y-5">
                                <CallPlayer
                                    recordingUrl={workflowRun?.recording_url}
                                    userRecordingUrl={workflowRun?.user_recording_url}
                                    botRecordingUrl={workflowRun?.bot_recording_url}
                                    transcriptUrl={workflowRun?.transcript_url}
                                    logs={logs as Record<string, unknown> | null}
                                />

                                <Tabs defaultValue="transcript" className="w-full">
                                    <TabsList className="w-full grid grid-cols-2 h-10 mb-4">
                                        <TabsTrigger value="transcript" className="text-xs">
                                            Transcript
                                        </TabsTrigger>
                                        <TabsTrigger value="context" className="text-xs">
                                            Context
                                        </TabsTrigger>
                                    </TabsList>
                                    <TabsContent value="transcript" className="mt-0 min-h-[450px]">
                                        <TranscriptPanel
                                            logs={logs}
                                            isCompleted={workflowRun?.is_completed}
                                        />
                                    </TabsContent>
                                    <TabsContent value="context" className="mt-0">
                                        <ContextTabs
                                            initialContext={initialContext}
                                            gatheredContext={gatheredContext}
                                            rawPayload={workflowRun as unknown as Record<string, unknown>}
                                        />
                                    </TabsContent>
                                </Tabs>
                            </div>
                        </div>
                    </div>
                </div>
            </PlaybackProvider>
        );
    }

    return (
        <WorkflowLayout>
            {content}
            {/* Onboarding Tooltip */}
            {!isLoading && workflowRun && (
                <OnboardingTooltip
                    tooltipKey="customize_workflow"
                    title="Customize Your Workflow"
                    targetRef={customizeButtonRef}
                    message="Edit your workflow to adjust the voice agent's behavior, add new steps, or modify the conversation flow."
                    showNext={false}
                />
            )}
        </WorkflowLayout>
    );
}
