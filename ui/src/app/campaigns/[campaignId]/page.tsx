"use client";

import { format } from 'date-fns';
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  BarChart3,
  CalendarIcon,
  Check,
  CheckCircle2,
  Clock,
  Download,
  FileSpreadsheet,
  FileText,
  Info,
  Pause,
  Pencil,
  Phone,
  PhoneCall,
  Play,
  RotateCcw,
  Settings,
  StopCircle,
  Users,
  Zap,
} from 'lucide-react';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import React, { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';

import {
  downloadCampaignReportApiV1CampaignCampaignIdReportGet,
  getCampaignApiV1CampaignCampaignIdGet,
  getCampaignSourceDownloadUrlApiV1CampaignCampaignIdSourceDownloadUrlGet,
  pauseCampaignApiV1CampaignCampaignIdPausePost,
  resumeCampaignApiV1CampaignCampaignIdResumePost,
  startCampaignApiV1CampaignCampaignIdStartPost,
} from '@/client/sdk.gen';
import type { CampaignResponse } from '@/client/types.gen';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Calendar } from '@/components/ui/calendar';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { Progress } from '@/components/ui/progress';
import { Separator } from '@/components/ui/separator';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { CampaignRuns } from '@/components/workflow-runs';
import { useOrganizationTimezone } from '@/hooks/useOrganizationTimezone';
import { useAuth } from '@/lib/auth';
import { formatDate, formatDateTime } from '@/lib/dateTime';

import {
  CampaignAnalyticsData,
  CampaignAnalyticsView,
} from './components/CampaignAnalyticsView';
import { CampaignCandidatesView } from './components/CampaignCandidatesView';
import { CampaignControlDialogs } from './components/CampaignControlDialogs';

export default function CampaignDetailPage() {
  const { user, getAccessToken, redirectToLogin, loading } = useAuth();
  const organizationTimezone = useOrganizationTimezone();
  const router = useRouter();
  const params = useParams();
  const searchParams = useSearchParams();
  const campaignId = parseInt(params.campaignId as string);

  // Redirect if not authenticated
  useEffect(() => {
    if (!loading && !user) {
      redirectToLogin();
    }
  }, [loading, user, redirectToLogin]);

  // Campaign state
  const [campaign, setCampaign] = useState<CampaignResponse | null>(null);
  const [isLoadingCampaign, setIsLoadingCampaign] = useState(true);

  // Analytics state
  const [analytics, setAnalytics] = useState<CampaignAnalyticsData | null>(null);
  const [isLoadingAnalytics, setIsLoadingAnalytics] = useState(true);

  // Active Tab
  const [activeTab, setActiveTab] = useState('analytics');

  // Action states
  const [isExecutingAction, setIsExecutingAction] = useState(false);
  const [isDownloadingReport, setIsDownloadingReport] = useState(false);

  // Dialog states
  const [isRerunOpen, setIsRerunOpen] = useState(false);
  const [isStopOpen, setIsStopOpen] = useState(false);

  // Report date range state
  const [reportStartDate, setReportStartDate] = useState<Date | undefined>(undefined);
  const [reportStartTime, setReportStartTime] = useState('00:00');
  const [reportEndDate, setReportEndDate] = useState<Date | undefined>(undefined);
  const [reportEndTime, setReportEndTime] = useState('23:59');
  const [isReportPopoverOpen, setIsReportPopoverOpen] = useState(false);

  // Fetch campaign details
  const fetchCampaign = useCallback(async () => {
    if (!user) return;
    setIsLoadingCampaign(true);
    try {
      const accessToken = await getAccessToken();
      const response = await getCampaignApiV1CampaignCampaignIdGet({
        path: {
          campaign_id: campaignId,
        },
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });

      if (response.data) {
        setCampaign(response.data);
      }
    } catch (error) {
      console.error('Failed to fetch campaign:', error);
      toast.error('Failed to load campaign details');
    } finally {
      setIsLoadingCampaign(false);
    }
  }, [user, getAccessToken, campaignId]);

  // Fetch campaign analytics
  const fetchAnalytics = useCallback(async () => {
    if (!user) return;
    setIsLoadingAnalytics(true);
    try {
      const accessToken = await getAccessToken();
      const res = await fetch(`/api/v1/campaign/${campaignId}/analytics`, {
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });
      if (res.ok) {
        const data = await res.json();
        setAnalytics(data);
      }
    } catch (err) {
      console.error('Failed to load campaign analytics:', err);
    } finally {
      setIsLoadingAnalytics(false);
    }
  }, [user, getAccessToken, campaignId]);

  // Initial load
  useEffect(() => {
    fetchCampaign();
    fetchAnalytics();
  }, [fetchCampaign, fetchAnalytics]);

  const handleRefreshAll = () => {
    fetchCampaign();
    fetchAnalytics();
  };

  // Handle back navigation
  const handleBack = () => {
    router.push('/campaigns');
  };

  // Handle workflow link click
  const handleWorkflowClick = () => {
    if (campaign) {
      router.push(`/workflow/${campaign.workflow_id}`);
    }
  };

  // Handle CSV download
  const handleDownloadCsv = async () => {
    if (!user || !campaign || campaign.source_type !== 'csv') return;

    try {
      const accessToken = await getAccessToken();
      const response = await getCampaignSourceDownloadUrlApiV1CampaignCampaignIdSourceDownloadUrlGet({
        path: {
          campaign_id: campaignId,
        },
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });

      if (response.data?.download_url) {
        window.open(response.data.download_url, '_blank');
      } else {
        toast.error('Failed to get download URL');
      }
    } catch (error) {
      console.error('Failed to download CSV:', error);
      toast.error('Failed to download CSV file');
    }
  };

  // Build ISO datetime string from date + time
  const buildDateTime = (date: Date | undefined, time: string): string | undefined => {
    if (!date) return undefined;
    const [hours, minutes] = time.split(':').map(Number);
    const combined = new Date(date);
    combined.setHours(hours, minutes, 0, 0);
    return combined.toISOString();
  };

  // Handle download report
  const handleDownloadReport = async () => {
    if (!user) return;
    setIsDownloadingReport(true);
    setIsReportPopoverOpen(false);
    try {
      const accessToken = await getAccessToken();
      const startDate = buildDateTime(reportStartDate, reportStartTime);
      const endDate = buildDateTime(reportEndDate, reportEndTime);

      const response = await downloadCampaignReportApiV1CampaignCampaignIdReportGet({
        path: {
          campaign_id: campaignId,
        },
        query: {
          start_date: startDate,
          end_date: endDate,
        },
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
        parseAs: 'blob',
      });

      if (response.data) {
        const blob = response.data as Blob;
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `campaign_${campaignId}_report.csv`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        window.URL.revokeObjectURL(url);
        toast.success('Report downloaded');
      } else {
        toast.error('Failed to download report');
      }
    } catch (error) {
      console.error('Failed to download report:', error);
      toast.error('Failed to download report');
    } finally {
      setIsDownloadingReport(false);
    }
  };

  const handleClearDateRange = () => {
    setReportStartDate(undefined);
    setReportStartTime('00:00');
    setReportEndDate(undefined);
    setReportEndTime('23:59');
  };

  // Handle start campaign
  const handleStart = async () => {
    if (!user) return;
    setIsExecutingAction(true);
    try {
      const accessToken = await getAccessToken();
      const response = await startCampaignApiV1CampaignCampaignIdStartPost({
        path: {
          campaign_id: campaignId,
        },
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });

      if (response.data) {
        setCampaign(response.data);
        toast.success('Campaign started');
        handleRefreshAll();
      } else if (response.error) {
        let errorMsg = 'Failed to start campaign';
        if (typeof response.error === 'string') {
          errorMsg = response.error;
        } else if (response.error && typeof response.error === 'object') {
          errorMsg = (response.error as unknown as { detail?: string }).detail || JSON.stringify(response.error);
        }
        toast.error(errorMsg);
      }
    } catch (error) {
      console.error('Failed to start campaign:', error);
      toast.error('Failed to start campaign');
    } finally {
      setIsExecutingAction(false);
    }
  };

  // Handle pause campaign
  const handlePause = async () => {
    if (!user) return;
    setIsExecutingAction(true);
    try {
      const accessToken = await getAccessToken();
      const response = await pauseCampaignApiV1CampaignCampaignIdPausePost({
        path: {
          campaign_id: campaignId,
        },
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });

      if (response.data) {
        setCampaign(response.data);
        toast.success('Campaign paused');
        handleRefreshAll();
      }
    } catch (error) {
      console.error('Failed to pause campaign:', error);
      toast.error('Failed to pause campaign');
    } finally {
      setIsExecutingAction(false);
    }
  };

  // Handle resume campaign
  const handleResume = async () => {
    if (!user) return;
    setIsExecutingAction(true);
    try {
      const accessToken = await getAccessToken();
      const response = await resumeCampaignApiV1CampaignCampaignIdResumePost({
        path: {
          campaign_id: campaignId,
        },
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
      });

      if (response.data) {
        setCampaign(response.data);
        toast.success('Campaign resumed');
        handleRefreshAll();
      } else if (response.error) {
        let errorMsg = 'Failed to resume campaign';
        if (typeof response.error === 'string') {
          errorMsg = response.error;
        } else if (response.error && typeof response.error === 'object') {
          errorMsg = (response.error as unknown as { detail?: string }).detail || JSON.stringify(response.error);
        }
        toast.error(errorMsg);
      }
    } catch (error) {
      console.error('Failed to resume campaign:', error);
      toast.error('Failed to resume campaign');
    } finally {
      setIsExecutingAction(false);
    }
  };

  // State badge styling
  const renderStateBadge = (state: string) => {
    switch (state.toLowerCase()) {
      case 'running':
        return (
          <Badge className="bg-emerald-500/15 text-emerald-400 border border-emerald-500/30 font-medium px-2.5 py-0.5">
            <span className="relative flex h-2 w-2 mr-1.5">
              <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-emerald-400 opacity-75"></span>
              <span className="relative inline-flex rounded-full h-2 w-2 bg-emerald-500"></span>
            </span>
            Running
          </Badge>
        );
      case 'paused':
        return (
          <Badge className="bg-amber-500/15 text-amber-400 border border-amber-500/30 font-medium px-2.5 py-0.5">
            <Pause className="h-3 w-3 mr-1" />
            Paused
          </Badge>
        );
      case 'created':
        return (
          <Badge variant="secondary" className="px-2.5 py-0.5 font-medium">
            <Clock className="h-3 w-3 mr-1 text-muted-foreground" />
            Created
          </Badge>
        );
      case 'completed':
        return (
          <Badge className="bg-blue-500/15 text-blue-400 border border-blue-500/30 font-medium px-2.5 py-0.5">
            <CheckCircle2 className="h-3 w-3 mr-1" />
            Completed
          </Badge>
        );
      case 'failed':
        return (
          <Badge variant="destructive" className="px-2.5 py-0.5">
            <AlertCircle className="h-3 w-3 mr-1" />
            Failed
          </Badge>
        );
      default:
        return <Badge variant="outline">{state}</Badge>;
    }
  };

  const canEdit = campaign && ['created', 'running', 'paused'].includes(campaign.state);
  const sortedLogs = (campaign?.logs ?? []).slice().reverse();

  const getLogIcon = (level: string) => {
    switch (level) {
      case 'error':
        return <AlertCircle className="h-4 w-4 text-destructive" />;
      case 'warning':
        return <AlertTriangle className="h-4 w-4 text-amber-500" />;
      default:
        return <Info className="h-4 w-4 text-blue-500" />;
    }
  };

  const getLogBadgeVariant = (level: string): 'destructive' | 'secondary' | 'outline' => {
    switch (level) {
      case 'error':
        return 'destructive';
      case 'warning':
        return 'outline';
      default:
        return 'secondary';
    }
  };

  const formatLogTimestamp = (ts: string) => {
    const d = new Date(ts);
    if (isNaN(d.getTime())) return ts;
    return formatDateTime(d, organizationTimezone);
  };

  if (isLoadingCampaign) {
    return (
      <div className="container mx-auto p-6 space-y-6">
        <div className="animate-pulse space-y-4">
          <div className="h-10 bg-muted rounded w-1/3"></div>
          <div className="grid grid-cols-4 gap-4 h-28">
            {[1, 2, 3, 4].map((i) => (
              <div key={i} className="bg-muted rounded-xl"></div>
            ))}
          </div>
          <div className="h-96 bg-muted rounded-xl"></div>
        </div>
      </div>
    );
  }

  if (!campaign) {
    return (
      <div className="container mx-auto p-12 text-center space-y-4">
        <AlertCircle className="h-12 w-12 text-muted-foreground mx-auto" />
        <h2 className="text-xl font-semibold">Campaign not found</h2>
        <p className="text-sm text-muted-foreground">The requested campaign does not exist or access was denied.</p>
        <Button onClick={handleBack} variant="outline">
          <ArrowLeft className="h-4 w-4 mr-2" />
          Back to Campaigns
        </Button>
      </div>
    );
  }

  // Progress calculations
  const totalCount = campaign.total_queued_count || campaign.total_rows || 0;
  const executedCount = campaign.executed_count || campaign.processed_rows || 0;
  const progressPct = totalCount > 0 ? Math.min(Math.round((executedCount / totalCount) * 100), 100) : 0;

  return (
    <div className="container mx-auto p-6 space-y-6 max-w-7xl">
      {/* Top Breadcrumb & Controls Header */}
      <div>
        <Button
          variant="ghost"
          size="sm"
          onClick={handleBack}
          className="mb-3 -ml-2 text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="h-4 w-4 mr-1.5" />
          Back to Campaigns
        </Button>

        {/* Hero Title & Actions Header */}
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 pb-4 border-b">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="text-2xl sm:text-3xl font-bold tracking-tight">{campaign.name}</h1>
              {renderStateBadge(campaign.state)}
            </div>
            <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
              <span>
                Created {formatDate(campaign.created_at, organizationTimezone)}
              </span>
              <span>•</span>
              <button
                onClick={handleWorkflowClick}
                className="text-primary hover:underline font-medium flex items-center gap-1"
              >
                <Zap className="h-3 w-3" />
                {campaign.workflow_name}
              </button>
              <span>•</span>
              <span>
                Source: <span className="capitalize font-mono">{campaign.source_type}</span>
              </span>
              {campaign.telephony_configuration_name && (
                <>
                  <span>•</span>
                  <span className="flex items-center gap-1">
                    <Phone className="h-3 w-3 text-muted-foreground" />
                    {campaign.telephony_configuration_name}
                  </span>
                </>
              )}
            </div>
          </div>

          {/* Action Buttons Toolbar */}
          <div className="flex flex-wrap items-center gap-2">
            {/* Start button */}
            {campaign.state === 'created' && (
              <Button
                onClick={handleStart}
                disabled={isExecutingAction}
                className="bg-primary text-primary-foreground hover:bg-primary/90 shadow-sm"
              >
                <Play className="h-4 w-4 mr-1.5" />
                Start Campaign
              </Button>
            )}

            {/* Pause button */}
            {campaign.state === 'running' && (
              <Button
                variant="outline"
                onClick={handlePause}
                disabled={isExecutingAction}
                className="border-amber-500/40 text-amber-500 hover:bg-amber-500/10"
              >
                <Pause className="h-4 w-4 mr-1.5" />
                Pause
              </Button>
            )}

            {/* Resume button */}
            {campaign.state === 'paused' && (
              <Button
                onClick={handleResume}
                disabled={isExecutingAction}
                className="bg-emerald-600 hover:bg-emerald-700 text-white shadow-sm"
              >
                <Play className="h-4 w-4 mr-1.5" />
                Resume
              </Button>
            )}

            {/* Stop Campaign button */}
            {['running', 'paused'].includes(campaign.state) && (
              <Button
                variant="outline"
                onClick={() => setIsStopOpen(true)}
                disabled={isExecutingAction}
                className="border-destructive/40 text-destructive hover:bg-destructive/10"
              >
                <StopCircle className="h-4 w-4 mr-1.5" />
                Stop
              </Button>
            )}

            {/* Re-run Campaign button */}
            {['completed', 'failed', 'paused', 'running'].includes(campaign.state) && (
              <Button
                variant="outline"
                onClick={() => setIsRerunOpen(true)}
                disabled={isExecutingAction}
                className="border-primary/40 hover:bg-primary/10"
              >
                <RotateCcw className="h-4 w-4 mr-1.5 text-primary" />
                Re-run Campaign
              </Button>
            )}

            {/* Download Report Popover */}
            <Popover open={isReportPopoverOpen} onOpenChange={setIsReportPopoverOpen}>
              <PopoverTrigger asChild>
                <Button variant="outline" size="sm" disabled={isDownloadingReport}>
                  <Download className="h-3.5 w-3.5 mr-1.5" />
                  Export Report
                </Button>
              </PopoverTrigger>
              <PopoverContent className="w-auto p-4" align="end">
                <div className="space-y-4">
                  <div className="text-sm font-semibold">Download CSV Run Report</div>
                  <div className="grid gap-3">
                    <div className="space-y-1.5">
                      <Label className="text-xs">From Date</Label>
                      <div className="flex gap-2">
                        <Popover>
                          <PopoverTrigger asChild>
                            <Button variant="outline" size="sm" className="w-[140px] justify-start text-left font-normal text-xs">
                              <CalendarIcon className="mr-2 h-3.5 w-3.5" />
                              {reportStartDate ? format(reportStartDate, 'MMM dd, yyyy') : 'Start date'}
                            </Button>
                          </PopoverTrigger>
                          <PopoverContent className="w-auto p-0" align="start">
                            <Calendar
                              mode="single"
                              selected={reportStartDate}
                              onSelect={setReportStartDate}
                              disabled={(date) => (reportEndDate ? date > reportEndDate : false)}
                            />
                          </PopoverContent>
                        </Popover>
                        <Input
                          type="time"
                          value={reportStartTime}
                          onChange={(e) => setReportStartTime(e.target.value)}
                          className="w-[90px] h-8 text-xs font-mono"
                        />
                      </div>
                    </div>
                    <div className="space-y-1.5">
                      <Label className="text-xs">To Date</Label>
                      <div className="flex gap-2">
                        <Popover>
                          <PopoverTrigger asChild>
                            <Button variant="outline" size="sm" className="w-[140px] justify-start text-left font-normal text-xs">
                              <CalendarIcon className="mr-2 h-3.5 w-3.5" />
                              {reportEndDate ? format(reportEndDate, 'MMM dd, yyyy') : 'End date'}
                            </Button>
                          </PopoverTrigger>
                          <PopoverContent className="w-auto p-0" align="start">
                            <Calendar
                              mode="single"
                              selected={reportEndDate}
                              onSelect={setReportEndDate}
                              disabled={(date) => (reportStartDate ? date < reportStartDate : false)}
                            />
                          </PopoverContent>
                        </Popover>
                        <Input
                          type="time"
                          value={reportEndTime}
                          onChange={(e) => setReportEndTime(e.target.value)}
                          className="w-[90px] h-8 text-xs font-mono"
                        />
                      </div>
                    </div>
                  </div>
                  <Separator />
                  <div className="flex justify-between items-center gap-2">
                    <Button variant="ghost" size="sm" onClick={handleClearDateRange} className="text-xs">
                      Clear
                    </Button>
                    <Button size="sm" onClick={handleDownloadReport} disabled={isDownloadingReport} className="text-xs">
                      <Download className="h-3 w-3 mr-1" />
                      {reportStartDate || reportEndDate ? 'Download Filtered' : 'Download All'}
                    </Button>
                  </div>
                </div>
              </PopoverContent>
            </Popover>

            {/* Edit Button */}
            {canEdit && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => router.push(`/campaigns/${campaignId}/edit`)}
              >
                <Pencil className="h-3.5 w-3.5 mr-1.5" />
                Edit
              </Button>
            )}
          </div>
        </div>
      </div>

      {/* Progress & Live Execution Summary Bar */}
      <Card className="bg-card/70 border shadow-xs">
        <CardContent className="p-4 sm:p-5">
          <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-4 mb-3">
            <div className="flex items-center gap-3">
              <div className="p-2.5 rounded-xl bg-primary/10 text-primary">
                <Activity className="h-5 w-5" />
              </div>
              <div>
                <div className="text-xs text-muted-foreground uppercase tracking-wider font-medium">
                  Campaign Call Execution
                </div>
                <div className="text-lg font-bold">
                  {executedCount.toLocaleString()}{' '}
                  <span className="text-sm font-normal text-muted-foreground">
                    of {totalCount.toLocaleString()} candidates processed
                  </span>
                </div>
              </div>
            </div>

            <div className="flex items-center gap-6 text-xs">
              <div>
                <span className="text-muted-foreground block">Max Concurrency:</span>
                <span className="font-semibold text-foreground">
                  {campaign.max_concurrency ? `${campaign.max_concurrency} simultaneous calls` : 'Default'}
                </span>
              </div>
              <div>
                <span className="text-muted-foreground block">Rate Limit:</span>
                <span className="font-semibold text-foreground">
                  {campaign.rate_limit_per_second}/s
                </span>
              </div>
              <div className="text-right">
                <span className="text-muted-foreground block">Progress:</span>
                <span className="font-bold text-primary text-sm">{progressPct}%</span>
              </div>
            </div>
          </div>

          <Progress value={progressPct} className="h-2" />
        </CardContent>
      </Card>

      {/* Tabs Navigation Layout */}
      <Tabs value={activeTab} onValueChange={setActiveTab} className="space-y-6">
        <TabsList className="bg-muted/60 p-1 border rounded-xl w-full sm:w-auto flex flex-wrap gap-1">
          <TabsTrigger value="analytics" className="gap-2 text-xs py-2 px-3">
            <BarChart3 className="h-3.5 w-3.5" />
            Analytics & Graphs
          </TabsTrigger>
          <TabsTrigger value="candidates" className="gap-2 text-xs py-2 px-3">
            <Users className="h-3.5 w-3.5" />
            Candidates & Leads
            {totalCount > 0 && (
              <Badge variant="secondary" className="ml-1 text-[10px] py-0 px-1.5 font-mono">
                {totalCount}
              </Badge>
            )}
          </TabsTrigger>
          <TabsTrigger value="runs" className="gap-2 text-xs py-2 px-3">
            <PhoneCall className="h-3.5 w-3.5" />
            Call History & Runs
            {executedCount > 0 && (
              <Badge variant="secondary" className="ml-1 text-[10px] py-0 px-1.5 font-mono">
                {executedCount}
              </Badge>
            )}
          </TabsTrigger>
          <TabsTrigger value="reports" className="gap-2 text-xs py-2 px-3">
            <FileSpreadsheet className="h-3.5 w-3.5" />
            Reports & Export
          </TabsTrigger>
          <TabsTrigger value="settings" className="gap-2 text-xs py-2 px-3">
            <Settings className="h-3.5 w-3.5" />
            Configuration & Logs
          </TabsTrigger>
        </TabsList>

        {/* Tab 1: Analytics & Graphs */}
        <TabsContent value="analytics" className="outline-none focus:ring-0">
          <CampaignAnalyticsView
            analytics={analytics}
            isLoading={isLoadingAnalytics}
            onRefresh={fetchAnalytics}
          />
        </TabsContent>

        {/* Tab 2: Candidates & Leads */}
        <TabsContent value="candidates" className="outline-none focus:ring-0">
          <CampaignCandidatesView
            campaignId={campaignId}
            getAccessToken={getAccessToken}
            onCandidateAdded={handleRefreshAll}
          />
        </TabsContent>

        {/* Tab 3: Workflow Runs */}
        <TabsContent value="runs" className="outline-none focus:ring-0 space-y-4">
          <CampaignRuns
            campaignId={campaignId}
            workflowId={campaign.workflow_id}
            searchParams={searchParams}
          />
        </TabsContent>

        {/* Tab 4: Reports & Export */}
        <TabsContent value="reports" className="outline-none focus:ring-0 space-y-6">
          <Card className="border">
            <CardHeader>
              <CardTitle className="text-base flex items-center gap-2">
                <FileSpreadsheet className="h-4 w-4 text-primary" />
                Campaign Report & Export
              </CardTitle>
              <CardDescription>
                Download exhaustive CSV reports including subscriber numbers, call dispositions, durations, transcript links, and recording URLs.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-6">
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4 p-4 rounded-xl bg-muted/30 border">
                <div>
                  <span className="text-xs text-muted-foreground block">Total Dispatched Calls</span>
                  <span className="text-2xl font-bold font-mono">{executedCount}</span>
                </div>
                <div>
                  <span className="text-xs text-muted-foreground block">Source File / Type</span>
                  <span className="text-sm font-medium font-mono capitalize">
                    {campaign.source_type} ({campaign.source_id.split('/').pop()})
                  </span>
                </div>
                <div>
                  <span className="text-xs text-muted-foreground block">Completed Date</span>
                  <span className="text-sm font-medium">
                    {campaign.completed_at
                      ? formatDateTime(campaign.completed_at, organizationTimezone)
                      : 'In progress / Created'}
                  </span>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-3">
                <Button
                  onClick={handleDownloadReport}
                  disabled={isDownloadingReport}
                  className="bg-primary text-primary-foreground"
                >
                  <Download className="h-4 w-4 mr-2" />
                  {isDownloadingReport ? 'Generating Report...' : 'Download Complete CSV Report'}
                </Button>

                {campaign.source_type === 'csv' && (
                  <Button variant="outline" onClick={handleDownloadCsv}>
                    <FileText className="h-4 w-4 mr-2" />
                    Download Original Source CSV
                  </Button>
                )}
              </div>
            </CardContent>
          </Card>
        </TabsContent>

        {/* Tab 5: Configuration & Logs */}
        <TabsContent value="settings" className="outline-none focus:ring-0 space-y-6">
          {/* Campaign Details Card */}
          <Card className="border">
            <CardHeader>
              <CardTitle className="text-base">Campaign Details</CardTitle>
              <CardDescription>Source and execution parameters</CardDescription>
            </CardHeader>
            <CardContent>
              <dl className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5 text-xs">
                <div>
                  <dt className="text-muted-foreground font-medium">Workflow Agent</dt>
                  <dd className="mt-1">
                    <button
                      onClick={handleWorkflowClick}
                      className="text-primary hover:underline font-semibold"
                    >
                      {campaign.workflow_name}
                    </button>
                  </dd>
                </div>
                <div>
                  <dt className="text-muted-foreground font-medium">Source Type</dt>
                  <dd className="mt-1 capitalize font-medium">{campaign.source_type}</dd>
                </div>
                <div>
                  <dt className="text-muted-foreground font-medium">Source File / Key</dt>
                  <dd className="mt-1 font-mono break-all text-[11px]">
                    {campaign.source_id.split('/').pop()}
                  </dd>
                </div>
                <div>
                  <dt className="text-muted-foreground font-medium">Telephony Configuration</dt>
                  <dd className="mt-1 font-medium">
                    {campaign.telephony_configuration_id ? (
                      <button
                        onClick={() => router.push(`/telephony-configurations/${campaign.telephony_configuration_id}`)}
                        className="text-primary hover:underline"
                      >
                        {campaign.telephony_configuration_name || `#${campaign.telephony_configuration_id}`}
                      </button>
                    ) : (
                      <span className="text-muted-foreground">Not assigned</span>
                    )}
                  </dd>
                </div>
                {campaign.started_at && (
                  <div>
                    <dt className="text-muted-foreground font-medium">Started At</dt>
                    <dd className="mt-1 font-medium">
                      {formatDateTime(campaign.started_at, organizationTimezone)}
                    </dd>
                  </div>
                )}
                {campaign.completed_at && (
                  <div>
                    <dt className="text-muted-foreground font-medium">Completed At</dt>
                    <dd className="mt-1 font-medium">
                      {formatDateTime(campaign.completed_at, organizationTimezone)}
                    </dd>
                  </div>
                )}
                {campaign.parent_campaign_id && (
                  <div>
                    <dt className="text-muted-foreground font-medium">Redial Of</dt>
                    <dd className="mt-1">
                      <button
                        onClick={() => router.push(`/campaigns/${campaign.parent_campaign_id}`)}
                        className="text-primary hover:underline"
                      >
                        Campaign #{campaign.parent_campaign_id}
                      </button>
                    </dd>
                  </div>
                )}
                {campaign.redialed_campaign_id && (
                  <div>
                    <dt className="text-muted-foreground font-medium">Redialed As</dt>
                    <dd className="mt-1">
                      <button
                        onClick={() => router.push(`/campaigns/${campaign.redialed_campaign_id}`)}
                        className="text-primary hover:underline"
                      >
                        Campaign #{campaign.redialed_campaign_id}
                      </button>
                    </dd>
                  </div>
                )}
              </dl>
            </CardContent>
          </Card>

          {/* Concurrency and Retries Settings */}
          <Card className="border">
            <CardHeader>
              <CardTitle className="text-base">Concurrency & Retries Configuration</CardTitle>
            </CardHeader>
            <CardContent className="space-y-5 text-xs">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <div>
                  <dt className="text-muted-foreground font-medium">Max Concurrent Calls</dt>
                  <dd className="mt-1 font-semibold text-sm">
                    {campaign.max_concurrency ? campaign.max_concurrency : 'Organization Default'}
                  </dd>
                </div>
                <div>
                  <dt className="text-muted-foreground font-medium">Dial Rate</dt>
                  <dd className="mt-1 font-semibold text-sm">
                    {campaign.rate_limit_per_second} calls / second
                  </dd>
                </div>
              </div>

              <Separator />

              <div>
                <div className="flex items-center justify-between mb-2">
                  <span className="font-medium text-foreground">Retry Rules</span>
                  {campaign.retry_config.enabled ? (
                    <Badge variant="default" className="gap-1">
                      <Check className="h-3 w-3" /> Enabled
                    </Badge>
                  ) : (
                    <Badge variant="secondary">Disabled</Badge>
                  )}
                </div>

                {campaign.retry_config.enabled && (
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 p-3 bg-muted/30 rounded-lg border mt-2">
                    <div>
                      <span className="text-muted-foreground block">Max Retries</span>
                      <span className="font-semibold text-sm">{campaign.retry_config.max_retries}</span>
                    </div>
                    <div>
                      <span className="text-muted-foreground block">Retry Delay</span>
                      <span className="font-semibold text-sm">{campaign.retry_config.retry_delay_seconds}s</span>
                    </div>
                    <div>
                      <span className="text-muted-foreground block">Retry On</span>
                      <div className="flex flex-wrap gap-1 mt-1">
                        {campaign.retry_config.retry_on_busy && (
                          <Badge variant="outline" className="text-[10px]">Busy</Badge>
                        )}
                        {campaign.retry_config.retry_on_no_answer && (
                          <Badge variant="outline" className="text-[10px]">No Answer</Badge>
                        )}
                        {campaign.retry_config.retry_on_voicemail && (
                          <Badge variant="outline" className="text-[10px]">Voicemail</Badge>
                        )}
                      </div>
                    </div>
                  </div>
                )}
              </div>
            </CardContent>
          </Card>

          {/* Activity Log */}
          <Card className="border">
            <CardHeader>
              <CardTitle className="text-base flex items-center gap-2">
                <Clock className="h-4 w-4 text-primary" />
                Activity Log
              </CardTitle>
              <CardDescription>
                Recent campaign transitions, events, and operations (newest first)
              </CardDescription>
            </CardHeader>
            <CardContent>
              {sortedLogs.length === 0 ? (
                <p className="text-xs text-muted-foreground py-4 text-center">No activity recorded yet.</p>
              ) : (
                <ul className="space-y-3">
                  {sortedLogs.map((entry, idx) => (
                    <li
                      key={`${entry.ts}-${idx}`}
                      className="flex gap-3 border-b last:border-b-0 pb-3 last:pb-0 text-xs"
                    >
                      <div className="mt-0.5">{getLogIcon(entry.level)}</div>
                      <div className="flex-1 min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge variant={getLogBadgeVariant(entry.level)} className="text-[10px] py-0 px-1.5">
                            {entry.level}
                          </Badge>
                          <code className="text-[11px] text-muted-foreground">{entry.event}</code>
                          <span className="text-[11px] text-muted-foreground">
                            {formatLogTimestamp(entry.ts)}
                          </span>
                        </div>
                        <p className="mt-1 break-words font-medium text-foreground">{entry.message}</p>
                        {entry.details && Object.keys(entry.details).length > 0 && (
                          <details className="mt-1.5">
                            <summary className="text-[11px] text-muted-foreground cursor-pointer hover:text-foreground">
                              Details
                            </summary>
                            <pre className="mt-1.5 text-[11px] bg-muted/60 rounded p-2 overflow-x-auto whitespace-pre-wrap break-words font-mono">
                              {JSON.stringify(entry.details, null, 2)}
                            </pre>
                          </details>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      {/* Control Dialogs (Rerun & Stop) */}
      <CampaignControlDialogs
        campaignId={campaignId}
        campaignName={campaign.name}
        isRerunOpen={isRerunOpen}
        setIsRerunOpen={setIsRerunOpen}
        isStopOpen={isStopOpen}
        setIsStopOpen={setIsStopOpen}
        getAccessToken={getAccessToken}
        onCampaignUpdated={handleRefreshAll}
      />
    </div>
  );
}
