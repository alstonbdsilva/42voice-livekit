'use client';

import {
    ArrowLeft,
    Calendar,
    Check,
    ChevronLeft,
    ChevronRight,
    Copy,
    PhoneCall,
    Sparkles,
} from 'lucide-react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
import { toast } from 'sonner';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { copyTextToClipboard } from '@/lib/clipboard';
import { cn } from '@/lib/utils';

export type DispositionMeaning = 'green' | 'amber' | 'red' | 'gray';

export const DISPOSITION_COLOR_MAP: Record<string, { meaning: DispositionMeaning; label: string }> = {
    user_qualified: { meaning: 'green', label: 'User Qualified' },
    qualified: { meaning: 'green', label: 'Qualified' },
    completed: { meaning: 'green', label: 'Completed' },
    user_hangup: { meaning: 'amber', label: 'User Hangup' },
    no_answer: { meaning: 'amber', label: 'No Answer' },
    busy: { meaning: 'amber', label: 'Busy' },
    voicemail: { meaning: 'amber', label: 'Voicemail' },
    ended: { meaning: 'amber', label: 'Ended' },
    user_disqualified: { meaning: 'red', label: 'Disqualified' },
    disqualified: { meaning: 'red', label: 'Disqualified' },
    error: { meaning: 'red', label: 'Error' },
    failed: { meaning: 'red', label: 'Failed' },
    system_connect_error: { meaning: 'red', label: 'Connection Error' },
    pipeline_error: { meaning: 'red', label: 'Pipeline Error' },
};

export function getDispositionBadgeStyle(dispositionStr: string): { bg: string; text: string; border: string; label: string } {
    const cleanKey = dispositionStr.toLowerCase().trim().replace(/ /g, '_');
    const config = DISPOSITION_COLOR_MAP[cleanKey];

    let meaning: DispositionMeaning = 'gray';
    if (config) {
        meaning = config.meaning;
    } else if (cleanKey.includes('qualif') || cleanKey.includes('complete') || cleanKey === 'true') {
        meaning = 'green';
    } else if (cleanKey.includes('hangup') || cleanKey.includes('busy') || cleanKey.includes('no_answer') || cleanKey.includes('end')) {
        meaning = 'amber';
    } else if (cleanKey.includes('error') || cleanKey.includes('fail') || cleanKey.includes('disqual')) {
        meaning = 'red';
    }

    const formattedLabel = config?.label || dispositionStr.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());

    switch (meaning) {
        case 'green':
            return {
                bg: 'bg-emerald-500/10 dark:bg-emerald-500/20',
                text: 'text-emerald-700 dark:text-emerald-300',
                border: 'border-emerald-500/30',
                label: formattedLabel,
            };
        case 'amber':
            return {
                bg: 'bg-amber-500/10 dark:bg-amber-500/20',
                text: 'text-amber-700 dark:text-amber-300',
                border: 'border-amber-500/30',
                label: formattedLabel,
            };
        case 'red':
            return {
                bg: 'bg-rose-500/10 dark:bg-rose-500/20',
                text: 'text-rose-700 dark:text-rose-300',
                border: 'border-rose-500/30',
                label: formattedLabel,
            };
        case 'gray':
        default:
            return {
                bg: 'bg-zinc-500/10 dark:bg-zinc-500/20',
                text: 'text-zinc-700 dark:text-zinc-300',
                border: 'border-zinc-500/30',
                label: formattedLabel,
            };
    }
}

interface ConversationHeaderProps {
    agentName: string;
    targetWorkflowId: number;
    runId: number;
    createdDateFormatted?: string | null;
    disposition?: string | null;
    direction?: string | null;
    callerNumber?: string | null;
    summary?: string | null;
    tags?: string[];
    nodesVisited?: string[];
    onBack?: () => void;
    onPrev?: () => void;
    onNext?: () => void;
}

export function ConversationHeader({
    agentName,
    targetWorkflowId,
    runId,
    createdDateFormatted,
    disposition,
    direction,
    callerNumber,
    summary,
    tags = [],
    nodesVisited = [],
    onBack,
    onPrev,
    onNext,
}: ConversationHeaderProps) {
    const router = useRouter();
    const [copiedRunId, setCopiedRunId] = useState(false);

    const handleCopyRunId = async () => {
        try {
            await copyTextToClipboard(String(runId));
            setCopiedRunId(true);
            toast.success('Run ID copied');
            setTimeout(() => setCopiedRunId(false), 2000);
        } catch {
            toast.error('Failed to copy Run ID');
        }
    };

    const dispStyle = getDispositionBadgeStyle(disposition || 'Ended');
    const isOutbound = direction?.toLowerCase().includes('outbound');
    const isInbound = direction?.toLowerCase().includes('inbound');

    return (
        <div className="space-y-4 rounded-xl border border-border bg-card p-5 shadow-sm">
            {/* Row 1: Navigation, Title, Badges & Actions */}
            <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex flex-wrap items-center gap-3">
                    <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={onBack || (() => router.back())}
                        aria-label="Go back to previous page"
                        className="-ml-2 h-8 px-2.5 text-muted-foreground hover:text-foreground gap-1.5"
                    >
                        <ArrowLeft className="h-4 w-4" />
                        <span className="text-xs font-medium">Back</span>
                    </Button>

                    <h1 className="text-xl font-bold tracking-tight text-foreground sm:text-2xl">
                        {agentName}
                    </h1>

                    {/* Direction Badge */}
                    {(isOutbound || isInbound) && (
                        <Badge
                            variant="outline"
                            className={cn(
                                'text-xs font-semibold px-2.5 py-0.5 border',
                                isOutbound
                                    ? 'bg-blue-500/10 text-blue-600 border-blue-500/30 dark:text-blue-400'
                                    : 'bg-indigo-500/10 text-indigo-600 border-indigo-500/30 dark:text-indigo-400'
                            )}
                        >
                            {isOutbound ? 'Outbound' : 'Inbound'}
                        </Badge>
                    )}

                    {/* Disposition Badge */}
                    <Badge
                        variant="outline"
                        className={cn('text-xs font-semibold px-2.5 py-0.5 border', dispStyle.bg, dispStyle.text, dispStyle.border)}
                    >
                        {dispStyle.label}
                    </Badge>
                </div>

                {/* Prev/Next & Customize Agent Buttons */}
                <div className="flex items-center gap-2">
                    {(onPrev || onNext) && (
                        <div className="flex items-center gap-1 border-r border-border pr-2">
                            <Button
                                type="button"
                                variant="outline"
                                size="icon"
                                onClick={onPrev}
                                disabled={!onPrev}
                                aria-label="Previous conversation"
                                className="h-8 w-8"
                            >
                                <ChevronLeft className="h-4 w-4" />
                            </Button>
                            <Button
                                type="button"
                                variant="outline"
                                size="icon"
                                onClick={onNext}
                                disabled={!onNext}
                                aria-label="Next conversation"
                                className="h-8 w-8"
                            >
                                <ChevronRight className="h-4 w-4" />
                            </Button>
                        </div>
                    )}

                    {targetWorkflowId > 0 && (
                        <Button asChild size="sm" className="gap-2 font-medium" aria-label="Customize Agent workflow">
                            <Link href={`/workflow/${targetWorkflowId}`}>
                                <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" />
                                </svg>
                                Customize Agent
                            </Link>
                        </Button>
                    )}
                </div>
            </div>

            {/* Row 2: Muted Details (Caller Number, Agent Name, Date w/ Timezone, Run ID copy) */}
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-muted-foreground border-t border-border/50 pt-3">
                {callerNumber && (
                    <span className="flex items-center gap-1.5 font-medium text-foreground">
                        <PhoneCall className="h-3.5 w-3.5 text-muted-foreground" />
                        {callerNumber}
                    </span>
                )}

                {createdDateFormatted && (
                    <span className="flex items-center gap-1.5">
                        <Calendar className="h-3.5 w-3.5 text-muted-foreground" />
                        {createdDateFormatted}
                    </span>
                )}

                <div className="flex items-center gap-1.5 rounded-md bg-muted/50 px-2 py-0.5 font-mono text-[11px]">
                    <span>Run ID: #{runId}</span>
                    <button
                        type="button"
                        onClick={handleCopyRunId}
                        aria-label="Copy Run ID to clipboard"
                        className="text-muted-foreground hover:text-foreground transition-colors"
                    >
                        {copiedRunId ? <Check className="h-3 w-3 text-emerald-500" /> : <Copy className="h-3 w-3" />}
                    </button>
                </div>
            </div>

            {/* AI Summary Block (Only shown if summary exists) */}
            {summary && (
                <div className="rounded-lg border border-primary/20 bg-primary/5 p-3.5">
                    <div className="flex items-center gap-2 text-xs font-semibold text-primary mb-1">
                        <Sparkles className="h-3.5 w-3.5" />
                        <span>AI Call Summary</span>
                    </div>
                    <p className="text-xs text-foreground/90 leading-relaxed">
                        {summary}
                    </p>
                </div>
            )}

            {/* Tags & Nodes Visited Breadcrumbs */}
            {(tags.length > 0 || nodesVisited.length > 0) && (
                <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                    {/* Call Tags as Chips */}
                    {tags.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1.5" role="list" aria-label="Call tags">
                            <span className="text-[11px] font-medium text-muted-foreground uppercase tracking-wider mr-1">Tags:</span>
                            {tags.map((tag, idx) => (
                                <Badge key={idx} variant="secondary" className="text-[11px] font-medium px-2 py-0.5 bg-muted border border-border/50">
                                    {tag}
                                </Badge>
                            ))}
                        </div>
                    )}

                    {/* Nodes Visited Breadcrumb */}
                    {nodesVisited.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1 text-xs text-muted-foreground" aria-label="Nodes visited flow">
                            <span className="text-[11px] font-medium text-muted-foreground uppercase tracking-wider mr-1">Flow:</span>
                            {nodesVisited.map((node, index) => (
                                <span key={index} className="flex items-center gap-1">
                                    {index > 0 && <span className="text-muted-foreground/60">→</span>}
                                    <span className="font-mono text-[11px] font-semibold text-foreground bg-muted/60 px-1.5 py-0.5 rounded border border-border/40">
                                        {node}
                                    </span>
                                </span>
                            ))}
                        </div>
                    )}
                </div>
            )}
        </div>
    );
}
