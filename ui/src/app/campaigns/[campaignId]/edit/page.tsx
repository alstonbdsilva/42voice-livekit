"use client";

import { ArrowLeft } from 'lucide-react';
import { useParams, useRouter } from 'next/navigation';
import { useCallback, useEffect, useState } from 'react';
import type { ITimezoneOption } from 'react-timezone-select';
import { toast } from 'sonner';

import {
    getCampaignApiV1CampaignCampaignIdGet,
    getCampaignDefaultsApiV1OrganizationsCampaignDefaultsGet,
    getWorkflowsSummaryApiV1WorkflowSummaryGet,
    listTelephonyConfigurationsApiV1OrganizationsTelephonyConfigsGet,
    updateCampaignApiV1CampaignCampaignIdPatch
} from '@/client/sdk.gen';
import type { CampaignResponse, TelephonyConfigurationListItem, WorkflowSummaryResponse } from '@/client/types.gen';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from '@/components/ui/select';
import { detailFromError } from '@/lib/apiError';
import { useAuth } from '@/lib/auth';

import CampaignAdvancedSettings, { getTimezoneValue, type TimeSlot } from '../../CampaignAdvancedSettings';
import CsvUploadSelector from '../../CsvUploadSelector';

export default function EditCampaignPage() {
    const { user, getAccessToken, redirectToLogin, loading } = useAuth();
    const router = useRouter();
    const params = useParams();
    const campaignId = parseInt(params.campaignId as string);

    // Loading state
    const [isLoading, setIsLoading] = useState(true);
    const [campaign, setCampaign] = useState<CampaignResponse | null>(null);

    // Form state
    const [campaignName, setCampaignName] = useState('');
    const [maxConcurrency, setMaxConcurrency] = useState<string>('');
    const [rateLimitPerSecond, setRateLimitPerSecond] = useState('1');
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [submitError, setSubmitError] = useState<string | null>(null);

    // Agent, carrier and contacts: editable until the campaign starts
    const [workflows, setWorkflows] = useState<WorkflowSummaryResponse[]>([]);
    const [telephonyConfigs, setTelephonyConfigs] = useState<TelephonyConfigurationListItem[]>([]);
    const [workflowId, setWorkflowId] = useState('');
    const [telephonyConfigId, setTelephonyConfigId] = useState('');
    const [newSource, setNewSource] = useState<{ id: string; name: string } | null>(null);

    // Limits state
    const [orgConcurrentLimit, setOrgConcurrentLimit] = useState<number>(2);
    const [defaultFromNumbersCount, setDefaultFromNumbersCount] = useState<number>(0);

    // Retry config state
    const [retryEnabled, setRetryEnabled] = useState(true);
    const [maxRetries, setMaxRetries] = useState<string>('2');
    const [retryDelaySeconds, setRetryDelaySeconds] = useState<string>('120');
    const [retryOnBusy, setRetryOnBusy] = useState(true);
    const [retryOnNoAnswer, setRetryOnNoAnswer] = useState(true);
    const [retryOnVoicemail, setRetryOnVoicemail] = useState(true);

    // Schedule config state
    const [scheduleEnabled, setScheduleEnabled] = useState(false);
    const [scheduleTimezone, setScheduleTimezone] = useState<ITimezoneOption | string>('UTC');
    const [timeSlots, setTimeSlots] = useState<TimeSlot[]>([
        { day_of_week: 0, start_time: '09:00', end_time: '17:00' },
    ]);
    // Circuit breaker config state
    const [circuitBreakerEnabled, setCircuitBreakerEnabled] = useState(true);
    const [circuitBreakerFailureThreshold, setCircuitBreakerFailureThreshold] = useState<string>('50');
    const [circuitBreakerWindowSeconds, setCircuitBreakerWindowSeconds] = useState<string>('120');
    const [circuitBreakerMinCalls, setCircuitBreakerMinCalls] = useState<string>('5');

    // Redirect if not authenticated
    useEffect(() => {
        if (!loading && !user) {
            redirectToLogin();
        }
    }, [loading, user, redirectToLogin]);

    // Fetch campaign and populate form
    const fetchCampaign = useCallback(async () => {
        if (!user) return;
        setIsLoading(true);
        try {
            const accessToken = await getAccessToken();
            const headers = { 'Authorization': `Bearer ${accessToken}` };
            const [response, defaultsResponse, configsResponse, workflowsResponse] = await Promise.all([
                getCampaignApiV1CampaignCampaignIdGet({
                    path: { campaign_id: campaignId },
                    headers,
                }),
                getCampaignDefaultsApiV1OrganizationsCampaignDefaultsGet({ headers }),
                listTelephonyConfigurationsApiV1OrganizationsTelephonyConfigsGet({ headers }),
                getWorkflowsSummaryApiV1WorkflowSummaryGet({ headers, query: { status: 'active' } }),
            ]);

            if (response.error || !response.data) {
                throw new Error(detailFromError(response.error, 'Failed to load campaign'));
            }
            if (defaultsResponse.error || !defaultsResponse.data) {
                throw new Error(detailFromError(defaultsResponse.error, 'Failed to load campaign limits'));
            }
            if (configsResponse.error || !configsResponse.data) {
                throw new Error(detailFromError(configsResponse.error, 'Failed to load telephony configurations'));
            }

            if (response.data) {
                const c = response.data;

                // Redirect if campaign is completed or failed
                if (['completed', 'failed'].includes(c.state)) {
                    router.replace(`/campaigns/${campaignId}`);
                    return;
                }

                // Pinned campaigns use their own caller IDs. Only legacy campaigns
                // without a selected configuration use the organization default.
                const selectedConfig = configsResponse.data.configurations.find(
                    (config) => config.id === c.telephony_configuration_id,
                );
                if (c.telephony_configuration_id != null && !selectedConfig) {
                    throw new Error('The campaign\'s telephony configuration could not be found');
                }
                setOrgConcurrentLimit(defaultsResponse.data.concurrent_call_limit);
                setDefaultFromNumbersCount(defaultsResponse.data.from_numbers_count);
                setTelephonyConfigs(configsResponse.data.configurations);
                setWorkflows(workflowsResponse.data ?? []);
                setWorkflowId(String(c.workflow_id));
                setTelephonyConfigId(c.telephony_configuration_id != null ? String(c.telephony_configuration_id) : '');
                setCampaign(c);

                // Populate form state
                setCampaignName(c.name);
                setRateLimitPerSecond(String(c.rate_limit_per_second));
                setMaxConcurrency(c.max_concurrency ? String(c.max_concurrency) : '');

                // Retry config
                setRetryEnabled(c.retry_config.enabled);
                setMaxRetries(String(c.retry_config.max_retries));
                setRetryDelaySeconds(String(c.retry_config.retry_delay_seconds));
                setRetryOnBusy(c.retry_config.retry_on_busy);
                setRetryOnNoAnswer(c.retry_config.retry_on_no_answer);
                setRetryOnVoicemail(c.retry_config.retry_on_voicemail);

                // Schedule config
                if (c.schedule_config) {
                    setScheduleEnabled(c.schedule_config.enabled);
                    setScheduleTimezone(c.schedule_config.timezone);
                    if (c.schedule_config.slots.length > 0) {
                        setTimeSlots(c.schedule_config.slots.map((s: TimeSlot) => ({ ...s })));
                    }
                }

                // Circuit breaker config
                const cb = (c as unknown as { circuit_breaker?: { enabled: boolean; failure_threshold: number; window_seconds: number; min_calls_in_window: number } }).circuit_breaker;
                if (cb) {
                    setCircuitBreakerEnabled(cb.enabled);
                    setCircuitBreakerFailureThreshold(String(Math.round(cb.failure_threshold * 100)));
                    setCircuitBreakerWindowSeconds(String(cb.window_seconds));
                    setCircuitBreakerMinCalls(String(cb.min_calls_in_window));
                }
            }
        } catch (error) {
            console.error('Failed to fetch campaign:', error);
            toast.error(error instanceof Error ? error.message : 'Failed to load campaign');
            router.replace(`/campaigns/${campaignId}`);
        } finally {
            setIsLoading(false);
        }
    }, [user, getAccessToken, campaignId, router]);

    // Initial load
    useEffect(() => {
        if (!loading && user) {
            fetchCampaign();
        }
    }, [fetchCampaign, loading, user]);

    const effectiveLimit = orgConcurrentLimit;

    // Caller IDs follow the configuration currently picked.
    const selectedConfig = telephonyConfigs.find((c) => String(c.id) === telephonyConfigId);
    const fromNumbersCount = selectedConfig ? selectedConfig.phone_number_count ?? 0 : defaultFromNumbersCount;
    const outboundBlockedReason = selectedConfig?.outbound_blocked_reason ?? null;

    const notStarted = campaign?.state === 'created';
    const isRedial = Boolean(campaign?.parent_campaign_id);

    // Handle form submission
    const handleSubmit = async (e: React.FormEvent) => {
        e.preventDefault();
        setSubmitError(null);

        if (!campaignName.trim()) {
            toast.error('Campaign name is required');
            return;
        }

        const maxConcurrencyValue = maxConcurrency ? Number(maxConcurrency) : null;
        if (maxConcurrencyValue !== null && (
            !Number.isInteger(maxConcurrencyValue) || maxConcurrencyValue < 1 || maxConcurrencyValue > effectiveLimit
        )) {
            toast.error(`Max concurrent calls must be between 1 and your organization limit (${effectiveLimit})`);
            return;
        }
        const dialRate = Number(rateLimitPerSecond);
        if (!Number.isInteger(dialRate) || dialRate < 1 || dialRate > orgConcurrentLimit) {
            toast.error(`Calls started per second must be between 1 and ${orgConcurrentLimit}`);
            return;
        }

        // Validate schedule slots if enabled
        if (scheduleEnabled) {
            if (timeSlots.length === 0) {
                toast.error('Add at least one time slot');
                return;
            }
            for (const slot of timeSlots) {
                if (slot.start_time >= slot.end_time) {
                    toast.error('Start time must be before end time for each slot');
                    return;
                }
            }
        }

        setIsSubmitting(true);

        try {
            const accessToken = await getAccessToken();

            const retryConfig = {
                enabled: retryEnabled,
                max_retries: parseInt(maxRetries) || 2,
                retry_delay_seconds: parseInt(retryDelaySeconds) || 120,
                retry_on_busy: retryOnBusy,
                retry_on_no_answer: retryOnNoAnswer,
                retry_on_voicemail: retryOnVoicemail,
            };

            const timezoneValue = getTimezoneValue(scheduleTimezone);
            const scheduleConfig = scheduleEnabled && timeSlots.length > 0
                ? {
                    enabled: true,
                    timezone: timezoneValue,
                    slots: timeSlots,
                }
                : {
                    enabled: false,
                    timezone: timezoneValue,
                    slots: [{ day_of_week: 0, start_time: '09:00', end_time: '17:00' }],
                };

            const circuitBreakerConfig = {
                enabled: circuitBreakerEnabled,
                failure_threshold: (parseInt(circuitBreakerFailureThreshold) || 50) / 100,
                window_seconds: parseInt(circuitBreakerWindowSeconds) || 120,
                min_calls_in_window: parseInt(circuitBreakerMinCalls) || 5,
            };


            const response = await updateCampaignApiV1CampaignCampaignIdPatch({
                path: { campaign_id: campaignId },
                body: {
                    name: campaignName,
                    retry_config: retryConfig,
                    max_concurrency: maxConcurrencyValue,
                    rate_limit_per_second: dialRate,
                    schedule_config: scheduleConfig,
                    circuit_breaker: circuitBreakerConfig,
                    // Sent only when changed; the server refuses them after the start.
                    ...(notStarted && Number(workflowId) !== campaign?.workflow_id
                        ? { workflow_id: Number(workflowId) }
                        : {}),
                    ...(notStarted && telephonyConfigId && Number(telephonyConfigId) !== campaign?.telephony_configuration_id
                        ? { telephony_configuration_id: Number(telephonyConfigId) }
                        : {}),
                    ...(notStarted && newSource ? { source_id: newSource.id } : {}),
                },
                headers: { 'Authorization': `Bearer ${accessToken}` },
            });

            if (response.error) {
                const errorMessage = detailFromError(response.error, 'Failed to update campaign');
                setSubmitError(errorMessage);
                toast.error(errorMessage);
                return;
            }

            if (response.data) {
                toast.success('Campaign updated successfully');
                router.push(`/campaigns/${campaignId}`);
            }
        } catch (error) {
            console.error('Failed to update campaign:', error);
            const errorMessage = 'Failed to update campaign';
            setSubmitError(errorMessage);
            toast.error(errorMessage);
        } finally {
            setIsSubmitting(false);
        }
    };

    const handleBack = () => {
        router.push(`/campaigns/${campaignId}`);
    };

    if (isLoading) {
        return (
            <div className="container mx-auto p-6 space-y-6 max-w-2xl">
                <div className="animate-pulse">
                    <div className="h-8 bg-muted rounded w-1/4 mb-4"></div>
                    <div className="h-64 bg-muted rounded"></div>
                </div>
            </div>
        );
    }

    if (!campaign) {
        return (
            <div className="container mx-auto p-6 space-y-6 max-w-2xl">
                <p className="text-center text-muted-foreground">Campaign not found</p>
            </div>
        );
    }

    return (
        <div className="container mx-auto px-6 py-8 pb-16 space-y-6">
            <div className="flex flex-col gap-1">
                <Button
                    variant="ghost"
                    onClick={handleBack}
                    className="w-fit -ml-2 mb-2 h-8 px-2 text-xs text-muted-foreground hover:text-foreground"
                >
                    <ArrowLeft className="h-3.5 w-3.5 mr-1.5" />
                    Back to Campaign
                </Button>
                <h1 className="text-2xl font-bold tracking-tight">Edit Campaign</h1>
                <p className="text-sm text-muted-foreground">Modify campaign settings and execution policies</p>
            </div>

            <form onSubmit={handleSubmit} className="space-y-6">
                <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
                    {/* Left Column: Basic Settings */}
                    <div className="lg:col-span-5 space-y-6">
                        <Card>
                            <CardHeader>
                                <CardTitle>Campaign Identity</CardTitle>
                                <CardDescription>
                                    Update campaign label and core attributes
                                </CardDescription>
                            </CardHeader>
                            <CardContent className="space-y-5">
                                <div className="space-y-2">
                                    <Label htmlFor="campaign-name">Campaign Name</Label>
                                    <Input
                                        id="campaign-name"
                                        placeholder="Enter campaign name"
                                        value={campaignName}
                                        onChange={(e) => setCampaignName(e.target.value)}
                                        maxLength={255}
                                        required
                                    />
                                    <p className="text-xs text-muted-foreground">
                                        Choose a descriptive name for your campaign
                                    </p>
                                </div>

                                <div className="space-y-2">
                                    <Label htmlFor="workflow">Workflow</Label>
                                    <Select value={workflowId} onValueChange={setWorkflowId} disabled={!notStarted}>
                                        <SelectTrigger id="workflow">
                                            <SelectValue placeholder="Select a workflow" />
                                        </SelectTrigger>
                                        <SelectContent>
                                            {/* The current agent stays selectable even if it was archived. */}
                                            {!workflows.some((w) => w.id === campaign.workflow_id) && (
                                                <SelectItem value={String(campaign.workflow_id)}>
                                                    {campaign.workflow_name} (#{campaign.workflow_id})
                                                </SelectItem>
                                            )}
                                            {workflows.map((w) => (
                                                <SelectItem key={w.id} value={String(w.id)}>
                                                    {w.name} (#{w.id})
                                                </SelectItem>
                                            ))}
                                        </SelectContent>
                                    </Select>
                                </div>

                                <div className="space-y-2">
                                    <Label htmlFor="telephony-config">Telephony Configuration</Label>
                                    <Select value={telephonyConfigId} onValueChange={setTelephonyConfigId} disabled={!notStarted}>
                                        <SelectTrigger id="telephony-config">
                                            <SelectValue placeholder="Organization default" />
                                        </SelectTrigger>
                                        <SelectContent>
                                            {telephonyConfigs.map((config) => (
                                                <SelectItem key={config.id} value={String(config.id)}>
                                                    {config.name} ({config.provider})
                                                    {config.is_default_outbound ? ' - default' : ''}
                                                </SelectItem>
                                            ))}
                                        </SelectContent>
                                    </Select>
                                </div>

                                {notStarted && !isRedial && (
                                    <div className="space-y-2">
                                        <CsvUploadSelector
                                            onFileUploaded={(id, name) => {
                                                setNewSource({ id, name });
                                                setSubmitError(null);
                                            }}
                                            selectedFileName={newSource?.name ?? campaign.source_id.split('/').pop()}
                                        />
                                        <p className="text-xs text-muted-foreground">
                                            Upload a file only if you want to replace the current contacts.
                                        </p>
                                    </div>
                                )}

                                {!notStarted && (
                                    <p className="rounded-md border border-dashed p-3 text-xs text-muted-foreground">
                                        The workflow, telephony configuration and contact file cannot be changed after the
                                        campaign has started. To use different ones, create a new campaign.
                                    </p>
                                )}
                            </CardContent>
                        </Card>
                    </div>

                    {/* Right Column: Advanced Execution Settings & Actions */}
                    <div className="lg:col-span-7 space-y-6">
                        <Card>
                            <CardHeader>
                                <CardTitle>Execution & Safety Settings</CardTitle>
                                <CardDescription>
                                    Update concurrency, retries, calling schedules, and circuit breakers
                                </CardDescription>
                            </CardHeader>
                            <CardContent>
                                <CampaignAdvancedSettings
                                    maxConcurrency={maxConcurrency}
                                    onMaxConcurrencyChange={setMaxConcurrency}
                                    effectiveLimit={effectiveLimit}
                                    orgConcurrentLimit={orgConcurrentLimit}
                                    fromNumbersCount={fromNumbersCount}
                                    rateLimitPerSecond={rateLimitPerSecond}
                                    onRateLimitPerSecondChange={setRateLimitPerSecond}
                                    outboundBlockedReason={outboundBlockedReason}
                                    retryEnabled={retryEnabled}
                                    onRetryEnabledChange={setRetryEnabled}
                                    maxRetries={maxRetries}
                                    onMaxRetriesChange={setMaxRetries}
                                    retryDelaySeconds={retryDelaySeconds}
                                    onRetryDelaySecondsChange={setRetryDelaySeconds}
                                    retryOnBusy={retryOnBusy}
                                    onRetryOnBusyChange={setRetryOnBusy}
                                    retryOnNoAnswer={retryOnNoAnswer}
                                    onRetryOnNoAnswerChange={setRetryOnNoAnswer}
                                    retryOnVoicemail={retryOnVoicemail}
                                    onRetryOnVoicemailChange={setRetryOnVoicemail}
                                    scheduleEnabled={scheduleEnabled}
                                    onScheduleEnabledChange={setScheduleEnabled}
                                    scheduleTimezone={scheduleTimezone}
                                    onScheduleTimezoneChange={setScheduleTimezone}
                                    timeSlots={timeSlots}
                                    onTimeSlotsChange={setTimeSlots}
                                    circuitBreakerEnabled={circuitBreakerEnabled}
                                    onCircuitBreakerEnabledChange={setCircuitBreakerEnabled}
                                    circuitBreakerFailureThreshold={circuitBreakerFailureThreshold}
                                    onCircuitBreakerFailureThresholdChange={setCircuitBreakerFailureThreshold}
                                    circuitBreakerWindowSeconds={circuitBreakerWindowSeconds}
                                    onCircuitBreakerWindowSecondsChange={setCircuitBreakerWindowSeconds}
                                    circuitBreakerMinCalls={circuitBreakerMinCalls}
                                    onCircuitBreakerMinCallsChange={setCircuitBreakerMinCalls}
                                />
                            </CardContent>
                        </Card>

                        {submitError && (
                            <div className="rounded-md bg-destructive/15 p-3 text-sm text-destructive">
                                {submitError}
                            </div>
                        )}

                        <div className="flex items-center gap-3">
                            <Button
                                type="submit"
                                size="lg"
                                className="flex-1"
                                disabled={isSubmitting || !campaignName.trim()}
                            >
                                {isSubmitting ? 'Saving...' : 'Save Changes'}
                            </Button>
                            <Button
                                type="button"
                                variant="outline"
                                size="lg"
                                onClick={handleBack}
                                disabled={isSubmitting}
                            >
                                Cancel
                            </Button>
                        </div>
                    </div>
                </div>
            </form>
        </div>
    );
}
