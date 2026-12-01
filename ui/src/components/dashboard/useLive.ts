"use client";

import { useEffect, useRef, useState } from "react";

import { LIVE_CALL_SEEDS } from "./mock";

export interface LivePoint {
    t: number;
    label: string;
    activeCalls: number;
    callsPerMin: number;
    latencyMs: number;
    errors: number;
    tokensPerMin: number;
}

export interface LiveCall {
    id: number;
    who: string;
    agent: string;
    org: string;
    direction: "inbound" | "outbound";
    seconds: number;
    sentiment: "positive" | "neutral" | "negative";
}

interface LiveOptions {
    /** Rough size of the thing being watched (calls). */
    scale: number;
    capacity: number;
    intervalMs?: number;
    points?: number;
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const timeLabel = (ms: number) =>
    new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });

/**
 * Simulates a realtime metrics stream with a random walk. This stands in for a
 * websocket/SSE feed: swap the interval body for real messages later and keep
 * the same `{ series, current, calls }` shape so the widgets don't change.
 */
export function useLiveMetrics({ scale, capacity, intervalMs = 2000, points = 60 }: LiveOptions) {
    const [series, setSeries] = useState<LivePoint[]>([]);
    const [calls, setCalls] = useState<LiveCall[]>([]);
    const [paused, setPaused] = useState(false);
    const state = useRef({ active: Math.max(2, Math.round(scale * 0.5)), latency: 520, nextId: 9100 });

    useEffect(() => {
        const now = Date.now();
        const s = state.current;
        const initial: LivePoint[] = [];
        for (let i = points - 1; i >= 0; i--) {
            s.active = clamp(Math.round(s.active + (Math.random() - 0.5) * scale * 0.18), 1, capacity);
            s.latency = clamp(s.latency + (Math.random() - 0.5) * 70, 380, 980);
            const t = now - i * intervalMs;
            initial.push({
                t,
                label: timeLabel(t),
                activeCalls: s.active,
                callsPerMin: Math.round(s.active * (2.4 + Math.random() * 0.8)),
                latencyMs: Math.round(s.latency),
                errors: Math.random() < 0.12 ? 1 : 0,
                tokensPerMin: Math.round(s.active * (950 + Math.random() * 300)),
            });
        }
        setSeries(initial);

        const sentiments: LiveCall["sentiment"][] = ["positive", "neutral", "negative"];
        setCalls(
            LIVE_CALL_SEEDS.slice(0, Math.max(3, Math.min(5, Math.round(scale / 4) + 2))).map((c) => ({
                ...c,
                seconds: c.startSec,
                sentiment: sentiments[c.id % 3],
            })),
        );
    }, [scale, capacity, intervalMs, points]);

    useEffect(() => {
        if (paused) return;
        const timer = window.setInterval(() => {
            const s = state.current;
            s.active = clamp(Math.round(s.active + (Math.random() - 0.48) * Math.max(2, scale * 0.14)), 1, capacity);
            s.latency = clamp(s.latency + (Math.random() - 0.5) * 70, 380, 980);
            const t = Date.now();
            const point: LivePoint = {
                t,
                label: timeLabel(t),
                activeCalls: s.active,
                callsPerMin: Math.round(s.active * (2.4 + Math.random() * 0.8)),
                latencyMs: Math.round(s.latency),
                errors: Math.random() < 0.12 ? 1 : 0,
                tokensPerMin: Math.round(s.active * (950 + Math.random() * 300)),
            };
            setSeries((prev) => [...prev.slice(-(points - 1)), point]);

            setCalls((prev) => {
                const grown = prev.map((c) => ({ ...c, seconds: c.seconds + intervalMs / 1000 }));
                // Occasionally end a call and start a new one so the table feels alive.
                if (Math.random() < 0.18 && grown.length > 2) {
                    grown.shift();
                }
                if (Math.random() < 0.22 && grown.length < 6) {
                    const seed = LIVE_CALL_SEEDS[Math.floor(Math.random() * LIVE_CALL_SEEDS.length)];
                    grown.push({
                        ...seed,
                        id: s.nextId++,
                        seconds: 0,
                        sentiment: (["positive", "neutral", "negative"] as const)[Math.floor(Math.random() * 3)],
                    });
                }
                return grown;
            });
        }, intervalMs);
        return () => window.clearInterval(timer);
    }, [paused, scale, capacity, intervalMs, points]);

    const current = series[series.length - 1];
    return { series, current, calls, paused, setPaused };
}

/** Re-renders every second so countdowns / "now" markers stay fresh. */
export function useNow(intervalMs = 1000): Date {
    const [now, setNow] = useState<Date>(() => new Date());
    useEffect(() => {
        const timer = window.setInterval(() => setNow(new Date()), intervalMs);
        return () => window.clearInterval(timer);
    }, [intervalMs]);
    return now;
}
