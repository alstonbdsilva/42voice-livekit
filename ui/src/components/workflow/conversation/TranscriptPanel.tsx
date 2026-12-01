'use client';

import { Bot, MessageSquare, Radio, UserRound } from 'lucide-react';
import React, { useEffect, useRef } from 'react';

import { Badge } from '@/components/ui/badge';
import type { WorkflowRunLogs } from '@/components/workflow/conversation';
import { usePlayback } from '@/context/PlaybackContext';
import { cn } from '@/lib/utils';

function formatTimestampMinutes(seconds?: number | null): string {
    if (seconds == null || Number.isNaN(seconds) || seconds < 0) return '00:00';
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

function getLatencyBadgeStyle(latencyMs?: number | null) {
    if (latencyMs == null || Number.isNaN(latencyMs)) return null;
    if (latencyMs < 800) {
        return {
            bg: 'bg-emerald-500/10 dark:bg-emerald-500/20',
            text: 'text-emerald-700 dark:text-emerald-300',
            border: 'border-emerald-500/30',
        };
    }
    if (latencyMs <= 1500) {
        return {
            bg: 'bg-amber-500/10 dark:bg-amber-500/20',
            text: 'text-amber-700 dark:text-amber-300',
            border: 'border-amber-500/30',
        };
    }
    return {
        bg: 'bg-rose-500/10 dark:bg-rose-500/20',
        text: 'text-rose-700 dark:text-rose-300',
        border: 'border-rose-500/30',
    };
}

interface TranscriptItem {
    id: string;
    speaker: 'user' | 'bot' | 'node';
    text: string;
    timestamp?: number; // timestamp in seconds from start
    latencyMs?: number | null;
    nodeName?: string;
}

interface TranscriptPanelProps {
    logs: WorkflowRunLogs | null;
    isCompleted?: boolean;
}

export function TranscriptPanel({ logs, isCompleted = true }: TranscriptPanelProps) {
    const { currentTime, seekToTime } = usePlayback();
    const scrollContainerRef = useRef<HTMLDivElement | null>(null);
    const userScrolledRef = useRef<boolean>(false);
    const itemRefs = useRef<Map<string, HTMLDivElement>>(new Map());

    // Extract transcript items from logs
    const items: TranscriptItem[] = [];
    const events = logs?.realtime_feedback_events ?? [];
    let firstEventTime: number | null = null;

    events.forEach((evt, idx) => {
        const evtTime = evt.timestamp ? new Date(evt.timestamp).getTime() / 1000 : null;
        if (firstEventTime === null && evtTime !== null) {
            firstEventTime = evtTime;
        }
        const relTime = evtTime !== null && firstEventTime !== null ? Math.max(0, evtTime - firstEventTime) : 0;

        if (evt.type === 'rtf-user-transcription' && evt.payload.final && evt.payload.text) {
            items.push({
                id: `user-${idx}`,
                speaker: 'user',
                text: evt.payload.text,
                timestamp: relTime,
            });
        } else if (evt.type === 'rtf-bot-text' && evt.payload.text) {
            // Find reasoning delay/latency in ms
            const latency = (evt.payload as { reasoning_delay_ms?: number })?.reasoning_delay_ms ?? null;
            items.push({
                id: `bot-${idx}`,
                speaker: 'bot',
                text: evt.payload.text,
                timestamp: relTime,
                latencyMs: latency,
            });
        } else if (evt.type === 'rtf-node-change' && evt.payload.node_name) {
            items.push({
                id: `node-${idx}`,
                speaker: 'node',
                text: evt.payload.node_name,
                nodeName: evt.payload.node_name,
            });
        }
    });

    const userAndBotItems = items.filter((item) => item.speaker !== 'node');
    const messageCount = userAndBotItems.length;

    // Find currently active message based on currentTime
    let activeItemId: string | null = null;
    for (let i = userAndBotItems.length - 1; i >= 0; i -= 1) {
        const item = userAndBotItems[i];
        if (item.timestamp != null && currentTime >= item.timestamp) {
            activeItemId = item.id;
            break;
        }
    }

    // Handle manual scroll tracking
    const handleScroll = () => {
        const el = scrollContainerRef.current;
        if (!el) return;
        const isNearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
        userScrolledRef.current = !isNearBottom;
    };

    // Auto-scroll active message into view if user hasn't manually scrolled away
    useEffect(() => {
        if (!activeItemId || userScrolledRef.current) return;
        const activeNode = itemRefs.current.get(activeItemId);
        if (activeNode) {
            activeNode.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        }
    }, [activeItemId]);

    return (
        <div className="flex flex-col h-full rounded-xl border border-border bg-card shadow-sm overflow-hidden">
            {/* Header */}
            <div className="flex items-center justify-between px-4 py-3 border-b border-border/80 bg-muted/30 shrink-0">
                <div className="flex items-center gap-2">
                    <MessageSquare className="h-4 w-4 text-primary" />
                    <h3 className="text-sm font-semibold text-foreground">Call Transcript</h3>
                </div>
                <div className="flex items-center gap-2">
                    <span className="text-xs text-muted-foreground font-mono">{messageCount} messages</span>
                    <Badge
                        variant="outline"
                        className={cn(
                            'text-[10px] font-semibold px-2 py-0.5 border',
                            isCompleted
                                ? 'bg-zinc-500/10 text-zinc-600 border-zinc-500/30 dark:text-zinc-400'
                                : 'bg-emerald-500/10 text-emerald-600 border-emerald-500/30 animate-pulse'
                        )}
                    >
                        {isCompleted ? (
                            'Ended'
                        ) : (
                            <span className="flex items-center gap-1">
                                <Radio className="h-3 w-3 text-emerald-500" /> Live
                            </span>
                        )}
                    </Badge>
                </div>
            </div>

            {/* Scrollable Transcript Messages */}
            <div
                ref={scrollContainerRef}
                onScroll={handleScroll}
                className="flex-1 overflow-y-auto p-4 space-y-3 min-h-0"
            >
                {items.length === 0 ? (
                    <div className="flex flex-col items-center justify-center h-48 text-center p-4">
                        <MessageSquare className="h-8 w-8 text-muted-foreground/50 mb-2" />
                        <p className="text-sm font-medium text-muted-foreground">No transcript messages captured</p>
                    </div>
                ) : (
                    items.map((item) => {
                        if (item.speaker === 'node') {
                            return (
                                <div key={item.id} className="flex items-center gap-2 my-3">
                                    <div className="h-px flex-1 bg-border/60" />
                                    <span className="text-[11px] font-mono font-semibold uppercase tracking-wider text-primary bg-primary/10 border border-primary/20 px-2.5 py-0.5 rounded-full">
                                        {item.nodeName}
                                    </span>
                                    <div className="h-px flex-1 bg-border/60" />
                                </div>
                            );
                        }

                        const isActive = activeItemId === item.id;
                        const isUser = item.speaker === 'user';
                        const latencyStyle = getLatencyBadgeStyle(item.latencyMs);

                        return (
                            <div
                                key={item.id}
                                ref={(el) => {
                                    if (el) itemRefs.current.set(item.id, el);
                                    else itemRefs.current.delete(item.id);
                                }}
                                onClick={() => item.timestamp != null && seekToTime(item.timestamp)}
                                role="button"
                                tabIndex={0}
                                aria-label={`Jump audio to ${isUser ? 'User' : 'Bot'} message at ${formatTimestampMinutes(item.timestamp)}`}
                                onKeyDown={(e) => {
                                    if (e.key === 'Enter' || e.key === ' ') {
                                        e.preventDefault();
                                        if (item.timestamp != null) seekToTime(item.timestamp);
                                    }
                                }}
                                className={cn(
                                    'group relative flex gap-3 p-3 rounded-xl border transition-all cursor-pointer select-none',
                                    isActive
                                        ? 'border-primary/50 bg-primary/10 shadow-sm'
                                        : 'border-border/60 bg-muted/20 hover:bg-muted/50 hover:border-border'
                                )}
                            >
                                {/* Speaker Avatar */}
                                <div
                                    className={cn(
                                        'flex h-7 w-7 shrink-0 items-center justify-center rounded-full border text-xs font-semibold mt-0.5',
                                        isUser
                                            ? 'border-sky-500/30 bg-sky-500/10 text-sky-600 dark:text-sky-400'
                                            : 'border-emerald-500/30 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400'
                                    )}
                                >
                                    {isUser ? <UserRound className="h-3.5 w-3.5" /> : <Bot className="h-3.5 w-3.5" />}
                                </div>

                                {/* Content */}
                                <div className="flex-1 space-y-1 min-w-0">
                                    <div className="flex items-center justify-between gap-2">
                                        <span className="text-xs font-semibold text-foreground">
                                            {isUser ? 'User' : 'Bot'}
                                        </span>
                                        <div className="flex items-center gap-2">
                                            {/* Latency Badge for Bot messages */}
                                            {!isUser && latencyStyle && item.latencyMs != null && (
                                                <Badge
                                                    variant="outline"
                                                    className={cn('text-[10px] font-mono px-1.5 py-0 border', latencyStyle.bg, latencyStyle.text, latencyStyle.border)}
                                                >
                                                    Latency {Math.round(item.latencyMs)}ms
                                                </Badge>
                                            )}

                                            {item.timestamp != null && (
                                                <span className="font-mono text-[11px] text-muted-foreground">
                                                    {formatTimestampMinutes(item.timestamp)}
                                                </span>
                                            )}
                                        </div>
                                    </div>

                                    <p className="text-xs text-foreground/90 leading-relaxed break-words">
                                        {item.text}
                                    </p>
                                </div>
                            </div>
                        );
                    })
                )}
            </div>
        </div>
    );
}
