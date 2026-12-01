// Sample data for the dashboards. Everything here is deterministic (seeded) so
// server and client renders match. Replace these builders with real API calls
// when the backend is ready — each widget only depends on the shapes below.

import { addDays, format, subDays } from "date-fns";

export function seeded(seed: number) {
    let a = seed >>> 0;
    return () => {
        a = (a + 0x6d2b79f5) >>> 0;
        let t = a;
        t = Math.imul(t ^ (t >>> 15), t | 1);
        t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}

export type Scope = "platform" | "partner" | "client";

const SCALE: Record<Scope, number> = { platform: 1, partner: 0.16, client: 0.03 };

export interface DailyPoint {
    date: string;
    label: string;
    inbound: number;
    outbound: number;
    minutes: number;
    cost: number;
    successRate: number;
}

export function buildDaily(scope: Scope, days: number): DailyPoint[] {
    const rnd = seeded(scope === "platform" ? 11 : scope === "partner" ? 23 : 37);
    const scale = SCALE[scope];
    const today = new Date();
    return Array.from({ length: days }, (_, i) => {
        const d = subDays(today, days - 1 - i);
        const weekend = d.getDay() === 0 || d.getDay() === 6;
        const base = (weekend ? 2600 : 4300) * scale;
        const trend = 1 + (i / days) * 0.25;
        const outbound = Math.round(base * 0.62 * trend * (0.85 + rnd() * 0.3));
        const inbound = Math.round(base * 0.38 * trend * (0.85 + rnd() * 0.3));
        const minutes = Math.round((inbound + outbound) * (2.6 + rnd() * 0.8));
        return {
            date: format(d, "yyyy-MM-dd"),
            label: format(d, days > 14 ? "MMM d" : "EEE d"),
            inbound,
            outbound,
            minutes,
            cost: Math.round(minutes * 0.042),
            successRate: Math.round(70 + rnd() * 18),
        };
    });
}

export interface HourlyPoint {
    hour: string;
    calls: number;
    answered: number;
}

export function buildHourly(scope: Scope): HourlyPoint[] {
    const rnd = seeded(scope === "platform" ? 5 : scope === "partner" ? 6 : 7);
    const scale = SCALE[scope];
    const nowHour = new Date().getHours();
    const curve = [2, 1, 1, 1, 2, 4, 9, 18, 34, 48, 56, 60, 52, 58, 62, 57, 49, 38, 26, 18, 12, 8, 5, 3];
    return Array.from({ length: nowHour + 1 }, (_, h) => {
        const calls = Math.round(curve[h] * 8 * scale * (0.85 + rnd() * 0.3)) + 1;
        return {
            hour: `${h.toString().padStart(2, "0")}:00`,
            calls,
            answered: Math.round(calls * (0.62 + rnd() * 0.2)),
        };
    });
}

export interface OutcomeSlice {
    name: string;
    value: number;
    color: string;
}

export function buildOutcomes(scope: Scope): OutcomeSlice[] {
    const scale = SCALE[scope];
    const v = (n: number) => Math.max(1, Math.round(n * scale));
    return [
        { name: "Qualified", value: v(9200), color: "#10b981" },
        { name: "Callback", value: v(5400), color: "#3b82f6" },
        { name: "Not interested", value: v(7100), color: "#f59e0b" },
        { name: "Voicemail", value: v(4300), color: "#8b5cf6" },
        { name: "No answer", value: v(3600), color: "#64748b" },
        { name: "Failed", value: v(900), color: "#f43f5e" },
    ];
}

export interface PartnerRow {
    id: number;
    name: string;
    clients: number;
    calls: number;
    minutes: number;
    revenue: number;
    successRate: number;
    trend: number;
}

export const PARTNERS: PartnerRow[] = [
    { id: 1, name: "Casa Infotech", clients: 24, calls: 18420, minutes: 51200, revenue: 6140, successRate: 82, trend: 12.4 },
    { id: 2, name: "Nova Telecom", clients: 17, calls: 13880, minutes: 38900, revenue: 4670, successRate: 78, trend: 6.1 },
    { id: 3, name: "BrightPath Digital", clients: 12, calls: 9150, minutes: 24100, revenue: 2890, successRate: 74, trend: -2.3 },
    { id: 4, name: "Orbit Solutions", clients: 9, calls: 6720, minutes: 17800, revenue: 2140, successRate: 80, trend: 9.7 },
    { id: 5, name: "Zenith Voice", clients: 6, calls: 3340, minutes: 9100, revenue: 1090, successRate: 69, trend: -5.8 },
];

export interface ClientRow {
    id: number;
    name: string;
    email: string;
    partner: string;
    agents: number;
    calls: number;
    minutes: number;
    plan: string;
    quota: number;
    status: "active" | "idle" | "limit";
}

export const CLIENTS: ClientRow[] = [
    { id: 101, name: "Aduri Iconic", email: "sales@aduri.in", partner: "Casa Infotech", agents: 4, calls: 3120, minutes: 8400, plan: "Growth", quota: 12000, status: "active" },
    { id: 102, name: "Sri Sai Realty", email: "ops@srisai.com", partner: "Casa Infotech", agents: 2, calls: 1840, minutes: 5100, plan: "Starter", quota: 6000, status: "limit" },
    { id: 103, name: "Medico Clinics", email: "hello@medico.health", partner: "Nova Telecom", agents: 3, calls: 2210, minutes: 6300, plan: "Growth", quota: 12000, status: "active" },
    { id: 104, name: "Urban Fitness", email: "team@urbanfit.co", partner: "Orbit Solutions", agents: 1, calls: 640, minutes: 1700, plan: "Starter", quota: 6000, status: "idle" },
    { id: 105, name: "LoanPoint Finance", email: "it@loanpoint.in", partner: "BrightPath Digital", agents: 5, calls: 4010, minutes: 11200, plan: "Scale", quota: 30000, status: "active" },
    { id: 106, name: "EduNext Academy", email: "admin@edunext.edu", partner: "Zenith Voice", agents: 2, calls: 980, minutes: 2600, plan: "Starter", quota: 6000, status: "idle" },
];

export interface AgentRow {
    id: number;
    name: string;
    calls: number;
    avgDuration: number;
    successRate: number;
    status: "live" | "idle" | "paused";
}

export const AGENTS: AgentRow[] = [
    { id: 1, name: "Aduri Iconic 2 Sales", calls: 842, avgDuration: 168, successRate: 84, status: "live" },
    { id: 2, name: "Appointment Booker", calls: 615, avgDuration: 121, successRate: 91, status: "live" },
    { id: 3, name: "Lead Qualifier", calls: 498, avgDuration: 204, successRate: 72, status: "idle" },
    { id: 4, name: "Payment Reminder", calls: 377, avgDuration: 96, successRate: 66, status: "paused" },
];

export interface Meeting {
    id: number;
    title: string;
    who: string;
    phone: string;
    time: string; // HH:mm
    durationMin: number;
    agent: string;
    status: "confirmed" | "pending" | "completed";
    source: "AI booked" | "Manual";
}

export function buildMeetings(): Meeting[] {
    return [
        { id: 1, title: "Product demo", who: "Ravi Kumar", phone: "+91 98480 11223", time: "09:30", durationMin: 30, agent: "Appointment Booker", status: "completed", source: "AI booked" },
        { id: 2, title: "Site visit — Plot 42", who: "Sneha Reddy", phone: "+91 99890 44120", time: "11:00", durationMin: 45, agent: "Aduri Iconic 2 Sales", status: "confirmed", source: "AI booked" },
        { id: 3, title: "Loan consultation", who: "Imran Sheikh", phone: "+91 90300 77811", time: "13:30", durationMin: 30, agent: "Lead Qualifier", status: "confirmed", source: "AI booked" },
        { id: 4, title: "Follow-up call", who: "Priya Nair", phone: "+91 98765 43210", time: "15:00", durationMin: 20, agent: "Appointment Booker", status: "pending", source: "Manual" },
        { id: 5, title: "Onboarding walkthrough", who: "Karthik Rao", phone: "+91 91000 22334", time: "16:30", durationMin: 60, agent: "Aduri Iconic 2 Sales", status: "confirmed", source: "AI booked" },
    ];
}

export interface WeekDay {
    date: Date;
    label: string;
    day: string;
    count: number;
    isToday: boolean;
}

export function buildWeek(): WeekDay[] {
    const counts = [3, 5, 4, 6, 2, 1, 0];
    const start = new Date();
    return Array.from({ length: 7 }, (_, i) => {
        const d = addDays(start, i);
        return { date: d, label: format(d, "EEE"), day: format(d, "d"), count: counts[i], isToday: i === 0 };
    });
}

export interface ActivityItem {
    id: number;
    text: string;
    detail: string;
    minutesAgo: number;
    tone: "success" | "warning" | "danger" | "info";
}

export const PLATFORM_ACTIVITY: ActivityItem[] = [
    { id: 1, text: "New partner onboarded", detail: "Zenith Voice • Starter plan", minutesAgo: 6, tone: "success" },
    { id: 2, text: "Concurrency limit reached", detail: "Nova Telecom • 10/10 calls", minutesAgo: 14, tone: "warning" },
    { id: 3, text: "Campaign completed", detail: "Casa Infotech • Diwali Leads • 2,400 calls", minutesAgo: 31, tone: "info" },
    { id: 4, text: "Twilio webhook error rate elevated", detail: "Region us-east • 2.1%", minutesAgo: 52, tone: "danger" },
    { id: 5, text: "Credits purchased", detail: "BrightPath Digital • $500", minutesAgo: 74, tone: "success" },
    { id: 6, text: "New client created", detail: "EduNext Academy via Zenith Voice", minutesAgo: 118, tone: "info" },
];

export const PARTNER_ACTIVITY: ActivityItem[] = [
    { id: 1, text: "Client reached 90% of quota", detail: "Sri Sai Realty • 5,100 / 6,000 min", minutesAgo: 9, tone: "warning" },
    { id: 2, text: "Campaign started", detail: "Aduri Iconic • Weekend Offer • 1,200 contacts", minutesAgo: 27, tone: "info" },
    { id: 3, text: "New client added", detail: "Urban Fitness • Starter plan", minutesAgo: 66, tone: "success" },
    { id: 4, text: "Agent published", detail: "Medico Clinics • Appointment Booker v4", minutesAgo: 95, tone: "success" },
    { id: 5, text: "Call failure spike", detail: "LoanPoint Finance • 6 failed in 10 min", minutesAgo: 140, tone: "danger" },
];

export const CLIENT_ACTIVITY: ActivityItem[] = [
    { id: 1, text: "Appointment booked by AI", detail: "Sneha Reddy • today 11:00", minutesAgo: 4, tone: "success" },
    { id: 2, text: "Call completed", detail: "Lead Qualifier • 3:12 • Qualified", minutesAgo: 11, tone: "info" },
    { id: 3, text: "Callback requested", detail: "+91 90300 77811 • tomorrow 10:00", minutesAgo: 25, tone: "warning" },
    { id: 4, text: "Campaign paused", detail: "Payment Reminder • daily cap reached", minutesAgo: 58, tone: "warning" },
    { id: 5, text: "Call failed", detail: "+91 99000 11122 • carrier rejected", minutesAgo: 83, tone: "danger" },
];

export interface ServiceHealth {
    name: string;
    detail: string;
    latencyMs: number;
    status: "operational" | "degraded" | "down";
    uptime: number;
}

export const SERVICES: ServiceHealth[] = [
    { name: "API Gateway", detail: "dashboard.42voice.com", latencyMs: 42, status: "operational", uptime: 99.99 },
    { name: "Speech-to-Text", detail: "Deepgram", latencyMs: 180, status: "operational", uptime: 99.95 },
    { name: "Text-to-Speech", detail: "ElevenLabs", latencyMs: 260, status: "operational", uptime: 99.92 },
    { name: "LLM", detail: "OpenAI gpt-4.1", latencyMs: 640, status: "degraded", uptime: 99.4 },
    { name: "Telephony", detail: "Twilio", latencyMs: 95, status: "operational", uptime: 99.97 },
    { name: "Database", detail: "PostgreSQL", latencyMs: 8, status: "operational", uptime: 100 },
];

export const LIVE_CALL_SEEDS = [
    { id: 9001, who: "+91 98480 11223", agent: "Aduri Iconic 2 Sales", org: "Aduri Iconic", direction: "outbound" as const, startSec: 312 },
    { id: 9002, who: "+64 21 555 0182", agent: "Appointment Booker", org: "Medico Clinics", direction: "inbound" as const, startSec: 148 },
    { id: 9003, who: "+91 99890 44120", agent: "Lead Qualifier", org: "LoanPoint Finance", direction: "outbound" as const, startSec: 95 },
    { id: 9004, who: "+91 90300 77811", agent: "Appointment Booker", org: "Sri Sai Realty", direction: "inbound" as const, startSec: 41 },
    { id: 9005, who: "+91 91000 22334", agent: "Payment Reminder", org: "Urban Fitness", direction: "outbound" as const, startSec: 17 },
];

export const PLAN_QUOTA = { name: "Growth", minutes: 12000, used: 8400, credits: 184.5, renews: "Oct 28" };
