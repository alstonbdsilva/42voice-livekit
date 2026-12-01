// Maps the Overview API payload to the props the dashboard widgets already take.

import { format } from "date-fns";

import type { DashboardOverviewResponse } from "@/client/types.gen";

import type { ActivityItem, DailyPoint, HourlyPoint, Meeting, OutcomeSlice, WeekDay } from "./mock";

const OUTCOME_COLORS = ["#10b981", "#3b82f6", "#f59e0b", "#8b5cf6", "#06b6d4", "#f43f5e", "#64748b"];

export function prettyLabel(raw: string): string {
    return raw.replace(/[_-]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

/** "2026-10-06" -> a local-midnight Date (avoids the UTC shift of `new Date(iso)`). */
export function parseLocalDate(iso: string): Date {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(y, m - 1, d);
}

export function toDailyPoints(data: DashboardOverviewResponse): DailyPoint[] {
    const long = data.days > 14;
    return data.daily.map((d) => {
        const total = d.inbound + d.outbound;
        return {
            date: d.date,
            label: format(parseLocalDate(d.date), long ? "MMM d" : "EEE d"),
            inbound: d.inbound,
            outbound: d.outbound,
            minutes: Math.round(d.minutes),
            cost: 0,
            successRate: total ? Math.round((d.completed / total) * 100) : 0,
        };
    });
}

export function toHourlyPoints(data: DashboardOverviewResponse): HourlyPoint[] {
    return data.hourly_today.map((h) => ({ hour: h.hour, calls: h.calls, answered: h.answered }));
}

export function toOutcomes(data: DashboardOverviewResponse): OutcomeSlice[] {
    return data.dispositions.map((d, i) => ({
        name: prettyLabel(d.name),
        value: d.count,
        color: OUTCOME_COLORS[i % OUTCOME_COLORS.length],
    }));
}

export function toMeetings(data: DashboardOverviewResponse): Meeting[] {
    return data.agenda.today.map((m) => ({
        id: m.id,
        title: m.title,
        who: m.who,
        phone: m.phone,
        time: m.time,
        durationMin: m.duration_min,
        agent: m.agent,
        status: m.status === "completed" || m.status === "pending" ? m.status : "confirmed",
        source: m.source === "Voice Agent" ? "AI booked" : "Manual",
    }));
}

export function toWeek(data: DashboardOverviewResponse): WeekDay[] {
    return data.agenda.week.map((w, i) => {
        const date = parseLocalDate(w.date);
        return { date, label: format(date, "EEE"), day: format(date, "d"), count: w.count, isToday: i === 0 };
    });
}

export function toActivity(data: DashboardOverviewResponse, nowMs: number): ActivityItem[] {
    return data.activity.map((a, i) => ({
        id: i,
        text: a.text,
        detail: a.detail,
        minutesAgo: Math.max(0, Math.round((nowMs - new Date(a.time).getTime()) / 60000)),
        tone: a.tone,
    }));
}

/** Percent change vs the previous period; undefined when there is nothing to compare. */
export function pctChange(current: number, previous: number): number | undefined {
    if (!previous) return current ? 100 : undefined;
    return ((current - previous) / previous) * 100;
}

export function formatClock(seconds: number): string {
    const m = Math.floor(seconds / 60);
    const s = Math.floor(seconds % 60);
    return `${m}:${s.toString().padStart(2, "0")}`;
}
