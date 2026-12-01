'use client';

import {
  Activity,
  BarChart2,
  Clock,
  PhoneCall,
  PieChart as PieIcon,
  Timer,
  TrendingUp,
} from 'lucide-react';
import React from 'react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';

import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

export interface CampaignAnalyticsData {
  total_leads: number;
  lead_states: {
    queued: number;
    processing: number;
    processed: number;
    failed: number;
  };
  total_calls: number;
  completed_calls: number;
  avg_duration_seconds: number;
  total_duration_seconds: number;
  connection_rate: number;
  disposition_distribution: Array<{
    disposition: string;
    count: number;
    percentage: number;
  }>;
  call_duration_distribution: Array<{
    bucket: string;
    count: number;
    percentage: number;
  }>;
  timeline: Array<{
    time: string;
    total: number;
    successful: number;
    failed: number;
  }>;
}

interface CampaignAnalyticsViewProps {
  analytics: CampaignAnalyticsData | null;
  isLoading: boolean;
  onRefresh?: () => void;
}

const DISPOSITION_COLORS: Record<string, string> = {
  'Answered / Completed': '#10b981', // emerald-500
  'Completed': '#10b981',
  'Answered': '#10b981',
  'Busy': '#3b82f6', // blue-500
  'No Answer': '#f97316', // orange-500
  'Voicemail': '#f59e0b', // amber-500
  'Failed / Error': '#ef4444', // red-500
  'Failed': '#ef4444',
  'Other': '#71717a', // zinc-500
};

const DURATION_COLORS: Record<string, string> = {
  '0-10s': '#64748b',
  '10-30s': '#38bdf8',
  '30-60s': '#818cf8',
  '60-120s': '#34d399',
  '>120s': '#10b981',
};

function formatSeconds(sec: number): string {
  if (!sec || sec <= 0) return '0s';
  const mins = Math.floor(sec / 60);
  const remainingSec = Math.round(sec % 60);
  if (mins === 0) return `${remainingSec}s`;
  return `${mins}m ${remainingSec}s`;
}

export function CampaignAnalyticsView({ analytics, isLoading }: CampaignAnalyticsViewProps) {
  if (isLoading) {
    return (
      <div className="space-y-6 animate-pulse">
        <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
          {[1, 2, 3, 4].map((i) => (
            <div key={i} className="h-28 bg-muted rounded-xl border" />
          ))}
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="h-80 bg-muted rounded-xl border" />
          <div className="h-80 bg-muted rounded-xl border" />
        </div>
      </div>
    );
  }

  if (!analytics || (analytics.total_calls === 0 && analytics.total_leads === 0)) {
    return (
      <Card className="border-dashed bg-card/50">
        <CardContent className="flex flex-col items-center justify-center py-16 text-center">
          <div className="p-4 rounded-full bg-primary/10 text-primary mb-4">
            <BarChart2 className="h-8 w-8" />
          </div>
          <h3 className="text-lg font-semibold mb-1">No Call Activity Yet</h3>
          <p className="text-sm text-muted-foreground max-w-md mb-4">
            Analytics and charts will automatically populate once the campaign begins executing calls.
          </p>
        </CardContent>
      </Card>
    );
  }

  // Pre-process disposition chart data
  const dispData = (analytics.disposition_distribution || []).map((item) => ({
    ...item,
    fill: DISPOSITION_COLORS[item.disposition] || '#a1a1aa',
  }));

  // Pre-process duration chart data
  const durData = (analytics.call_duration_distribution || []).map((item) => ({
    ...item,
    fill: DURATION_COLORS[item.bucket] || '#3b82f6',
  }));

  const timelineData = analytics.timeline || [];

  return (
    <div className="space-y-6">
      {/* KPI Stats Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <Card className="bg-gradient-to-br from-card to-card/50 border shadow-sm">
          <CardHeader className="flex flex-row items-center justify-between pb-2">
            <CardTitle className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
              Total Contacts
            </CardTitle>
            <PhoneCall className="h-4 w-4 text-primary" />
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold">{analytics.total_leads.toLocaleString()}</div>
            <div className="flex items-center gap-2 mt-2 text-xs text-muted-foreground">
              <span className="text-emerald-500 font-medium">
                {analytics.lead_states.processed} Completed
              </span>
              <span>•</span>
              <span className="text-blue-500 font-medium">
                {analytics.lead_states.queued} Queued
              </span>
            </div>
          </CardContent>
        </Card>

        <Card className="bg-gradient-to-br from-card to-card/50 border shadow-sm">
          <CardHeader className="flex flex-row items-center justify-between pb-2">
            <CardTitle className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
              Connection Rate
            </CardTitle>
            <TrendingUp className="h-4 w-4 text-emerald-500" />
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold text-emerald-500">
              {analytics.connection_rate}%
            </div>
            <p className="text-xs text-muted-foreground mt-2">
              {analytics.completed_calls} of {analytics.total_calls} calls connected
            </p>
          </CardContent>
        </Card>

        <Card className="bg-gradient-to-br from-card to-card/50 border shadow-sm">
          <CardHeader className="flex flex-row items-center justify-between pb-2">
            <CardTitle className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
              Average Duration
            </CardTitle>
            <Clock className="h-4 w-4 text-sky-500" />
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold">
              {formatSeconds(analytics.avg_duration_seconds)}
            </div>
            <p className="text-xs text-muted-foreground mt-2">
              Total talk: {formatSeconds(analytics.total_duration_seconds)}
            </p>
          </CardContent>
        </Card>

        <Card className="bg-gradient-to-br from-card to-card/50 border shadow-sm">
          <CardHeader className="flex flex-row items-center justify-between pb-2">
            <CardTitle className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
              Total Dispatched Calls
            </CardTitle>
            <Activity className="h-4 w-4 text-violet-500" />
          </CardHeader>
          <CardContent>
            <div className="text-2xl font-bold">{analytics.total_calls.toLocaleString()}</div>
            <div className="flex items-center gap-2 mt-2 text-xs">
              <Badge variant="outline" className="text-[10px] py-0 px-1.5 border-emerald-500/30 text-emerald-500">
                {analytics.completed_calls} Success
              </Badge>
              {analytics.total_calls - analytics.completed_calls > 0 && (
                <Badge variant="outline" className="text-[10px] py-0 px-1.5 border-amber-500/30 text-amber-500">
                  {analytics.total_calls - analytics.completed_calls} Other / Retries
                </Badge>
              )}
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Main Charts Row */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Outcome Breakdown Chart */}
        <Card className="border">
          <CardHeader>
            <div className="flex items-center justify-between">
              <div>
                <CardTitle className="text-base flex items-center gap-2">
                  <PieIcon className="h-4 w-4 text-primary" />
                  Call Outcome Breakdown
                </CardTitle>
                <CardDescription>
                  Distribution of call dispositions across all runs
                </CardDescription>
              </div>
              <Badge variant="secondary" className="font-mono text-xs">
                {dispData.reduce((acc, d) => acc + d.count, 0)} Calls
              </Badge>
            </div>
          </CardHeader>
          <CardContent>
            {dispData.length === 0 ? (
              <div className="h-[280px] flex items-center justify-center text-sm text-muted-foreground">
                No disposition data recorded yet
              </div>
            ) : (
              <div className="h-[280px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={dispData}
                    layout="vertical"
                    margin={{ top: 10, right: 30, left: 20, bottom: 5 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" opacity={0.1} horizontal={false} />
                    <XAxis type="number" tick={{ fontSize: 11 }} />
                    <YAxis
                      dataKey="disposition"
                      type="category"
                      width={130}
                      tick={{ fontSize: 11 }}
                    />
                    <Tooltip
                      content={({ active, payload }) => {
                        if (active && payload && payload[0]) {
                          const data = payload[0].payload;
                          return (
                            <div className="bg-popover border border-border shadow-xl rounded-lg p-2.5 text-xs">
                              <p className="font-semibold text-foreground">{data.disposition}</p>
                              <div className="flex items-center gap-2 mt-1">
                                <span className="text-muted-foreground">Count:</span>
                                <span className="font-bold">{data.count}</span>
                              </div>
                              <div className="flex items-center gap-2">
                                <span className="text-muted-foreground">Share:</span>
                                <span className="font-bold text-primary">{data.percentage}%</span>
                              </div>
                            </div>
                          );
                        }
                        return null;
                      }}
                    />
                    <Bar dataKey="count" radius={[0, 4, 4, 0]}>
                      {dispData.map((entry, index) => (
                        <Cell key={`cell-${index}`} fill={entry.fill} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </CardContent>
        </Card>

        {/* Call Duration Distribution */}
        <Card className="border">
          <CardHeader>
            <div className="flex items-center justify-between">
              <div>
                <CardTitle className="text-base flex items-center gap-2">
                  <Timer className="h-4 w-4 text-sky-500" />
                  Call Duration Distribution
                </CardTitle>
                <CardDescription>
                  Number of calls grouped by length
                </CardDescription>
              </div>
              <Badge variant="outline" className="text-xs">
                Avg {formatSeconds(analytics.avg_duration_seconds)}
              </Badge>
            </div>
          </CardHeader>
          <CardContent>
            {durData.length === 0 ? (
              <div className="h-[280px] flex items-center justify-center text-sm text-muted-foreground">
                No duration data recorded yet
              </div>
            ) : (
              <div className="h-[280px] w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={durData}
                    margin={{ top: 10, right: 20, left: 0, bottom: 5 }}
                  >
                    <CartesianGrid strokeDasharray="3 3" opacity={0.1} />
                    <XAxis dataKey="bucket" tick={{ fontSize: 11 }} />
                    <YAxis tick={{ fontSize: 11 }} />
                    <Tooltip
                      content={({ active, payload }) => {
                        if (active && payload && payload[0]) {
                          const data = payload[0].payload;
                          return (
                            <div className="bg-popover border border-border shadow-xl rounded-lg p-2.5 text-xs">
                              <p className="font-semibold text-foreground">Duration: {data.bucket}</p>
                              <div className="flex items-center gap-2 mt-1">
                                <span className="text-muted-foreground">Calls:</span>
                                <span className="font-bold">{data.count}</span>
                              </div>
                              <div className="flex items-center gap-2">
                                <span className="text-muted-foreground">Share:</span>
                                <span className="font-bold text-sky-500">{data.percentage}%</span>
                              </div>
                            </div>
                          );
                        }
                        return null;
                      }}
                    />
                    <Bar dataKey="count" radius={[4, 4, 0, 0]}>
                      {durData.map((entry, index) => (
                        <Cell key={`cell-${index}`} fill={entry.fill} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Timeline Chart */}
      {timelineData.length > 0 && (
        <Card className="border">
          <CardHeader>
            <div className="flex items-center justify-between">
              <div>
                <CardTitle className="text-base flex items-center gap-2">
                  <TrendingUp className="h-4 w-4 text-emerald-500" />
                  Call Progression Timeline
                </CardTitle>
                <CardDescription>
                  Hourly call volume and successful completions
                </CardDescription>
              </div>
            </div>
          </CardHeader>
          <CardContent>
            <div className="h-[240px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart
                  data={timelineData}
                  margin={{ top: 10, right: 30, left: 0, bottom: 0 }}
                >
                  <defs>
                    <linearGradient id="colorTotal" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#3b82f6" stopOpacity={0.4} />
                      <stop offset="95%" stopColor="#3b82f6" stopOpacity={0.0} />
                    </linearGradient>
                    <linearGradient id="colorSuccess" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#10b981" stopOpacity={0.4} />
                      <stop offset="95%" stopColor="#10b981" stopOpacity={0.0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" opacity={0.1} />
                  <XAxis dataKey="time" tick={{ fontSize: 10 }} />
                  <YAxis tick={{ fontSize: 11 }} />
                  <Tooltip
                    content={({ active, payload }) => {
                      if (active && payload && payload[0]) {
                        const data = payload[0].payload;
                        return (
                          <div className="bg-popover border border-border shadow-xl rounded-lg p-2.5 text-xs">
                            <p className="font-semibold text-foreground">{data.time}</p>
                            <div className="flex items-center gap-2 mt-1">
                              <span className="text-muted-foreground">Total:</span>
                              <span className="font-bold text-blue-500">{data.total}</span>
                            </div>
                            <div className="flex items-center gap-2">
                              <span className="text-muted-foreground">Successful:</span>
                              <span className="font-bold text-emerald-500">{data.successful}</span>
                            </div>
                            <div className="flex items-center gap-2">
                              <span className="text-muted-foreground">Failed/Busy:</span>
                              <span className="font-bold text-red-500">{data.failed}</span>
                            </div>
                          </div>
                        );
                      }
                      return null;
                    }}
                  />
                  <Legend />
                  <Area
                    type="monotone"
                    dataKey="total"
                    stroke="#3b82f6"
                    fillOpacity={1}
                    fill="url(#colorTotal)"
                    name="Total Dispatched"
                  />
                  <Area
                    type="monotone"
                    dataKey="successful"
                    stroke="#10b981"
                    fillOpacity={1}
                    fill="url(#colorSuccess)"
                    name="Answered / Completed"
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
