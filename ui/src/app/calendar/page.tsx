"use client";

import {
    AlertCircle,
    Bell,
    BellRing,
    Bot,
    Calendar as CalendarIcon,
    CalendarDays,
    Check,
    CheckCircle2,
    ChevronLeft,
    ChevronRight,
    Clock,
    Copy,
    Filter,
    Loader2,
    Mail,
    Phone,
    Plus,
    RefreshCw,
    Search,
    Sparkles,
    Trash2,
    User,
    Volume2,
    VolumeX,
    X,
    XCircle,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import {
    createCalendarAppointmentApiV1CalendarAppointmentsPost,
    deleteCalendarAppointmentApiV1CalendarAppointmentsAppointmentUuidDelete,
    listCalendarAppointmentsApiV1CalendarAppointmentsGet,
    updateCalendarAppointmentApiV1CalendarAppointmentsAppointmentUuidPatch,
} from "@/client/sdk.gen";
import type { AppointmentResponse } from "@/client/types.gen";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { useAuth } from "@/lib/auth";

export type Appointment = AppointmentResponse;

const REALTIME_POLL_INTERVAL_MS = 4000;

// Universal date normalizer: converts any raw date ("2026-10-9", "2026-10-09", etc.) into strict "YYYY-MM-DD"
const normalizeDateStr = (raw: string | undefined | null): string => {
    if (!raw) return "";
    const clean = String(raw).trim();
    const isoMatch = clean.match(/^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})/);
    if (isoMatch) {
        const y = isoMatch[1];
        const m = isoMatch[2].padStart(2, "0");
        const d = isoMatch[3].padStart(2, "0");
        return `${y}-${m}-${d}`;
    }
    const dmyMatch = clean.match(/^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})/);
    if (dmyMatch) {
        const d = dmyMatch[1].padStart(2, "0");
        const m = dmyMatch[2].padStart(2, "0");
        const y = dmyMatch[3];
        return `${y}-${m}-${d}`;
    }
    const parsed = new Date(clean);
    if (!isNaN(parsed.getTime())) {
        const y = parsed.getFullYear();
        const m = String(parsed.getMonth() + 1).padStart(2, "0");
        const d = String(parsed.getDate()).padStart(2, "0");
        return `${y}-${m}-${d}`;
    }
    return clean;
};

const toLocalDateString = (d: Date): string => {
    const year = d.getFullYear();
    const month = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
};

const formatDayString = (year: number, monthIndex: number, dayNum: number): string => {
    const m = String(monthIndex + 1).padStart(2, "0");
    const d = String(dayNum).padStart(2, "0");
    return `${year}-${m}-${d}`;
};

const playChimeSound = () => {
    try {
        const AudioContextClass =
            window.AudioContext ||
            (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
        if (!AudioContextClass) return;
        const ctx = new AudioContextClass();
        if (ctx.state === "suspended") {
            ctx.resume();
        }
        const now = ctx.currentTime;
        const osc1 = ctx.createOscillator();
        const osc2 = ctx.createOscillator();
        const gain = ctx.createGain();

        osc1.type = "sine";
        osc1.frequency.setValueAtTime(587.33, now);
        osc1.frequency.exponentialRampToValueAtTime(880, now + 0.12);

        osc2.type = "triangle";
        osc2.frequency.setValueAtTime(1174.66, now + 0.08);

        gain.gain.setValueAtTime(0.22, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.65);

        osc1.connect(gain);
        osc2.connect(gain);
        gain.connect(ctx.destination);

        osc1.start(now);
        osc2.start(now + 0.06);
        osc1.stop(now + 0.65);
        osc2.stop(now + 0.65);
    } catch {
        // audio might be blocked if no user interaction yet
    }
};

export default function CalendarPage() {
    const { user, getAccessToken, redirectToLogin, loading: authLoading } = useAuth();
    const [appointments, setAppointments] = useState<Appointment[]>([]);
    const [loading, setLoading] = useState(true);
    const [isRefreshing, setIsRefreshing] = useState(false);
    const [lastSyncTime, setLastSyncTime] = useState<Date>(new Date());
    const [liveSyncEnabled, setLiveSyncEnabled] = useState(true);
    const [soundEnabled, setSoundEnabled] = useState(true);
    const [browserNotificationsGranted, setBrowserNotificationsGranted] = useState(false);
    const [latestLiveBooking, setLatestLiveBooking] = useState<Appointment | null>(null);

    const [searchQuery, setSearchQuery] = useState("");
    const [statusFilter, setStatusFilter] = useState<string>("all");
    const [currentDate, setCurrentDate] = useState<Date>(new Date());
    const [selectedDate, setSelectedDate] = useState<string>(toLocalDateString(new Date()));
    const [isSidePanelOpen, setIsSidePanelOpen] = useState(false);
    const [activeView, setActiveView] = useState<"month" | "agenda">("month");

    const [isAddModalOpen, setIsAddModalOpen] = useState(false);
    const [modalMode, setModalMode] = useState<"create" | "edit">("create");
    const [saving, setSaving] = useState(false);

    const [formUuid, setFormUuid] = useState("");
    const [formCallerName, setFormCallerName] = useState("");
    const [formCallerPhone, setFormCallerPhone] = useState("");
    const [formCallerEmail, setFormCallerEmail] = useState("");
    const [formDate, setFormDate] = useState("");
    const [formTime, setFormTime] = useState("11:00 AM");
    const [formStatus, setFormStatus] = useState<string>("confirmed");
    const [formNotes, setFormNotes] = useState("");
    const [formAgentName, setFormAgentName] = useState("Voice Agent");
    const [formTitle, setFormTitle] = useState("Appointment");

    const knownUuidsRef = useRef<Set<string>>(new Set());
    const isInitialLoadRef = useRef(true);

    useEffect(() => {
        if (!authLoading && !user) {
            redirectToLogin();
        }
    }, [authLoading, user, redirectToLogin]);

    useEffect(() => {
        if (typeof window !== "undefined" && "Notification" in window) {
            setBrowserNotificationsGranted(Notification.permission === "granted");
        }
    }, []);

    const requestBrowserNotificationPermission = async () => {
        if (typeof window !== "undefined" && "Notification" in window) {
            try {
                const permission = await Notification.requestPermission();
                if (permission === "granted") {
                    setBrowserNotificationsGranted(true);
                    toast.success("Desktop notifications enabled for appointments!");
                } else {
                    setBrowserNotificationsGranted(false);
                    toast.info("Browser notifications disabled. In-app alerts remain active.");
                }
            } catch {
                // ignore
            }
        }
    };

    const triggerNewBookingNotification = useCallback(
        (apt: Appointment) => {
            if (soundEnabled) {
                playChimeSound();
            }

            setLatestLiveBooking(apt);

            if (
                typeof window !== "undefined" &&
                "Notification" in window &&
                Notification.permission === "granted"
            ) {
                try {
                    new Notification("📅 42Voice: New Appointment Booked!", {
                        body: `${apt.caller_name} for ${normalizeDateStr(apt.date)} at ${apt.time} (${apt.confirmation_id || "Confirmed"})`,
                        icon: "/42Voice_Logo.png",
                    });
                } catch {
                    // ignore
                }
            }

            toast.success(`🎉 New Booking: ${apt.caller_name}`, {
                description: `${normalizeDateStr(apt.date)} at ${apt.time} • ${apt.source || "Voice AI"}`,
                duration: 7000,
                action: {
                    label: "View",
                    onClick: () => {
                        setSelectedDate(normalizeDateStr(apt.date));
                        setIsSidePanelOpen(true);
                    },
                },
            });
        },
        [soundEnabled]
    );

    const fetchAppointments = useCallback(
        async (isSilent = false) => {
            if (!isSilent) {
                setIsRefreshing(true);
            }
            try {
                const accessToken = await getAccessToken();
                const res = await listCalendarAppointmentsApiV1CalendarAppointmentsGet({
                    headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : undefined,
                });

                if (res.data && Array.isArray(res.data)) {
                    const incoming: Appointment[] = res.data.map((a) => ({
                        ...a,
                        date: normalizeDateStr(a.date),
                    }));

                    if (!isInitialLoadRef.current && knownUuidsRef.current.size > 0) {
                        const newOnes = incoming.filter(
                            (a) => !knownUuidsRef.current.has(a.appointment_uuid)
                        );
                        if (newOnes.length > 0) {
                            triggerNewBookingNotification(newOnes[0]);
                        }
                    }

                    knownUuidsRef.current = new Set(incoming.map((a) => a.appointment_uuid));
                    isInitialLoadRef.current = false;

                    setAppointments(incoming);
                    setLastSyncTime(new Date());
                }
            } catch (error) {
                console.error("Failed to load appointments:", error);
            } finally {
                setLoading(false);
                setIsRefreshing(false);
            }
        },
        [getAccessToken, triggerNewBookingNotification]
    );

    useEffect(() => {
        if (!authLoading && user) {
            fetchAppointments(false);
        }
    }, [authLoading, user, fetchAppointments]);

    useEffect(() => {
        if (!liveSyncEnabled || authLoading || !user) return;
        const interval = setInterval(() => {
            fetchAppointments(true);
        }, REALTIME_POLL_INTERVAL_MS);
        return () => clearInterval(interval);
    }, [liveSyncEnabled, authLoading, user, fetchAppointments]);

    const filteredAppointments = useMemo(() => {
        return appointments.filter((apt) => {
            const matchesSearch =
                searchQuery === "" ||
                apt.caller_name.toLowerCase().includes(searchQuery.toLowerCase()) ||
                (apt.caller_phone && apt.caller_phone.includes(searchQuery)) ||
                (apt.caller_email &&
                    apt.caller_email.toLowerCase().includes(searchQuery.toLowerCase())) ||
                (apt.confirmation_id &&
                    apt.confirmation_id.toLowerCase().includes(searchQuery.toLowerCase())) ||
                (apt.notes && apt.notes.toLowerCase().includes(searchQuery.toLowerCase()));

            const matchesStatus = statusFilter === "all" || apt.status === statusFilter;
            return matchesSearch && matchesStatus;
        });
    }, [appointments, searchQuery, statusFilter]);

    const appointmentsByDate = useMemo(() => {
        const map: Record<string, Appointment[]> = {};
        for (const apt of filteredAppointments) {
            const d = normalizeDateStr(apt.date);
            if (!map[d]) map[d] = [];
            map[d].push(apt);
        }
        return map;
    }, [filteredAppointments]);

    const selectedDateAppointments = useMemo(() => {
        const normSelected = normalizeDateStr(selectedDate);
        return appointments.filter((a) => normalizeDateStr(a.date) === normSelected);
    }, [appointments, selectedDate]);

    const metrics = useMemo(() => {
        const todayStr = toLocalDateString(new Date());
        const total = appointments.length;
        const todayCount = appointments.filter((a) => normalizeDateStr(a.date) === todayStr).length;
        const voiceCount = appointments.filter(
            (a) =>
                a.source?.toLowerCase().includes("voice") ||
                a.agent_name?.toLowerCase().includes("agent")
        ).length;
        const manualCount = total - voiceCount;
        const confirmedCount = appointments.filter((a) => a.status === "confirmed").length;
        const completedCount = appointments.filter((a) => a.status === "completed").length;
        const cancelledCount = appointments.filter((a) => a.status === "cancelled").length;

        const voicePercentage = total > 0 ? Math.round((voiceCount / total) * 100) : 100;
        const confirmedPercentage = total > 0 ? Math.round((confirmedCount / total) * 100) : 100;

        return {
            total,
            todayCount,
            voiceCount,
            manualCount,
            confirmedCount,
            completedCount,
            cancelledCount,
            voicePercentage,
            confirmedPercentage,
        };
    }, [appointments]);

    const year = currentDate.getFullYear();
    const month = currentDate.getMonth();

    const monthNames = [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ];

    const prevMonth = () => {
        setCurrentDate(new Date(year, month - 1, 1));
    };

    const nextMonth = () => {
        setCurrentDate(new Date(year, month + 1, 1));
    };

    const goToToday = () => {
        const today = new Date();
        setCurrentDate(today);
        setSelectedDate(toLocalDateString(today));
    };

    const calendarDays = useMemo(() => {
        const firstDayOfMonth = new Date(year, month, 1).getDay();
        const daysInMonth = new Date(year, month + 1, 0).getDate();
        const daysInPrevMonth = new Date(year, month, 0).getDate();

        const days: {
            dateStr: string;
            dayNum: number;
            isCurrentMonth: boolean;
            isToday: boolean;
        }[] = [];
        const todayStr = toLocalDateString(new Date());

        for (let i = firstDayOfMonth - 1; i >= 0; i--) {
            const d = daysInPrevMonth - i;
            const prevMonthIndex = month === 0 ? 11 : month - 1;
            const prevYear = month === 0 ? year - 1 : year;
            const dateStr = formatDayString(prevYear, prevMonthIndex, d);
            days.push({
                dateStr,
                dayNum: d,
                isCurrentMonth: false,
                isToday: dateStr === todayStr,
            });
        }

        for (let d = 1; d <= daysInMonth; d++) {
            const dateStr = formatDayString(year, month, d);
            days.push({
                dateStr,
                dayNum: d,
                isCurrentMonth: true,
                isToday: dateStr === todayStr,
            });
        }

        const remaining = 42 - days.length;
        for (let d = 1; d <= remaining; d++) {
            const nextMonthIndex = month === 11 ? 0 : month + 1;
            const nextYear = month === 11 ? year + 1 : year;
            const dateStr = formatDayString(nextYear, nextMonthIndex, d);
            days.push({
                dateStr,
                dayNum: d,
                isCurrentMonth: false,
                isToday: dateStr === todayStr,
            });
        }

        return days;
    }, [year, month]);

    const handleDateClick = (dateStr: string) => {
        const norm = normalizeDateStr(dateStr);
        setSelectedDate(norm);
        setIsSidePanelOpen(true);
    };

    const handleOpenAddModal = (forDate?: string) => {
        setModalMode("create");
        setFormUuid("");
        setFormCallerName("");
        setFormCallerPhone("");
        setFormCallerEmail("");
        setFormDate(normalizeDateStr(forDate || selectedDate || toLocalDateString(new Date())));
        setFormTime("11:00 AM");
        setFormStatus("confirmed");
        setFormNotes("");
        setFormAgentName("Voice Agent");
        setFormTitle("Appointment");
        setIsAddModalOpen(true);
    };

    const handleOpenEditModal = (apt: Appointment) => {
        setModalMode("edit");
        setFormUuid(apt.appointment_uuid);
        setFormCallerName(apt.caller_name);
        setFormCallerPhone(apt.caller_phone || "");
        setFormCallerEmail(apt.caller_email || "");
        setFormDate(normalizeDateStr(apt.date));
        setFormTime(apt.time);
        setFormStatus(apt.status || "confirmed");
        setFormNotes(apt.notes || "");
        setFormAgentName(apt.agent_name || "Voice Agent");
        setFormTitle(apt.title || "Appointment");
        setIsAddModalOpen(true);
    };

    const handleSaveAppointment = async () => {
        if (!formCallerName.trim() || !formDate || !formTime) return;
        setSaving(true);
        const normalizedFormDate = normalizeDateStr(formDate);

        try {
            const accessToken = await getAccessToken();
            const headers = accessToken ? { Authorization: `Bearer ${accessToken}` } : undefined;
            if (modalMode === "create") {
                const res = await createCalendarAppointmentApiV1CalendarAppointmentsPost({
                    headers,
                    body: {
                        caller_name: formCallerName.trim(),
                        caller_phone: formCallerPhone.trim() || null,
                        caller_email: formCallerEmail.trim() || null,
                        date: normalizedFormDate,
                        time: formTime,
                        status: formStatus,
                        notes: formNotes.trim() || null,
                        agent_name: formAgentName,
                        title: formTitle,
                        source: "Manual",
                    },
                });
                if (res.data) {
                    toast.success("Appointment successfully created!");
                    await fetchAppointments(true);
                    setSelectedDate(normalizedFormDate);
                    setIsSidePanelOpen(true);
                    setIsAddModalOpen(false);
                }
            } else {
                const res =
                    await updateCalendarAppointmentApiV1CalendarAppointmentsAppointmentUuidPatch({
                        headers,
                        path: {
                            appointment_uuid: formUuid,
                        },
                        body: {
                            caller_name: formCallerName.trim(),
                            caller_phone: formCallerPhone.trim() || null,
                            caller_email: formCallerEmail.trim() || null,
                            date: normalizedFormDate,
                            time: formTime,
                            status: formStatus,
                            notes: formNotes.trim() || null,
                        },
                    });
                if (res.data) {
                    toast.success("Appointment updated!");
                    await fetchAppointments(true);
                    setIsAddModalOpen(false);
                }
            }
        } catch (error) {
            console.error("Error saving appointment:", error);
            toast.error("Failed to save appointment. Please try again.");
        } finally {
            setSaving(false);
        }
    };

    const handleQuickStatusChange = async (aptUuid: string, newStatus: string) => {
        try {
            const accessToken = await getAccessToken();
            const res =
                await updateCalendarAppointmentApiV1CalendarAppointmentsAppointmentUuidPatch({
                    headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : undefined,
                    path: {
                        appointment_uuid: aptUuid,
                    },
                    body: { status: newStatus },
                });
            if (res.data) {
                const updated = {
                    ...res.data,
                    date: normalizeDateStr(res.data.date),
                };
                toast.success(`Status updated to ${newStatus}`);
                setAppointments((prev) =>
                    prev.map((a) => (a.appointment_uuid === aptUuid ? updated : a))
                );
            }
        } catch (error) {
            console.error("Error updating status:", error);
            toast.error("Failed to update status");
        }
    };

    const handleDeleteAppointment = async (aptUuid: string) => {
        if (!confirm("Are you sure you want to delete this appointment?")) return;
        try {
            const accessToken = await getAccessToken();
            const res =
                await deleteCalendarAppointmentApiV1CalendarAppointmentsAppointmentUuidDelete({
                    headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : undefined,
                    path: {
                        appointment_uuid: aptUuid,
                    },
                });
            if (res.data) {
                toast.success("Appointment deleted");
                setAppointments((prev) => prev.filter((a) => a.appointment_uuid !== aptUuid));
            }
        } catch (error) {
            console.error("Error deleting appointment:", error);
            toast.error("Failed to delete appointment");
        }
    };

    const handleCopy = (text: string, label: string) => {
        navigator.clipboard.writeText(text);
        toast.success(`Copied ${label} to clipboard`);
    };

    const renderStatusBadge = (status?: string | null) => {
        switch (status) {
            case "confirmed":
                return (
                    <Badge
                        variant="outline"
                        className="border-emerald-500/40 bg-emerald-500/10 text-emerald-400 font-semibold gap-1 text-[11px]"
                    >
                        <Check className="h-3 w-3" /> Confirmed
                    </Badge>
                );
            case "completed":
                return (
                    <Badge
                        variant="outline"
                        className="border-blue-500/40 bg-blue-500/10 text-blue-400 font-semibold gap-1 text-[11px]"
                    >
                        <CheckCircle2 className="h-3 w-3" /> Completed
                    </Badge>
                );
            case "cancelled":
                return (
                    <Badge
                        variant="outline"
                        className="border-red-500/40 bg-red-500/10 text-red-400 font-semibold gap-1 text-[11px]"
                    >
                        <XCircle className="h-3 w-3" /> Cancelled
                    </Badge>
                );
            case "pending":
            default:
                return (
                    <Badge
                        variant="outline"
                        className="border-amber-500/40 bg-amber-500/10 text-amber-400 font-semibold gap-1 text-[11px]"
                    >
                        <Clock className="h-3 w-3" /> Pending
                    </Badge>
                );
        }
    };

    return (
        <div className="flex flex-col gap-6 p-6 min-h-screen bg-background text-foreground">
            {latestLiveBooking && (
                <div className="flex items-center justify-between p-4 rounded-xl border border-emerald-500/40 bg-gradient-to-r from-emerald-950/40 via-card to-emerald-950/20 shadow-lg animate-in fade-in slide-in-from-top-3 duration-300">
                    <div className="flex items-center gap-3">
                        <div className="w-9 h-9 rounded-full bg-emerald-500/20 border border-emerald-500/30 flex items-center justify-center text-emerald-400 shrink-0">
                            <Sparkles className="h-5 w-5 animate-pulse" />
                        </div>
                        <div>
                            <div className="flex items-center gap-2">
                                <span className="text-xs font-bold uppercase tracking-wider text-emerald-400">
                                    Live Call Booking Captured
                                </span>
                                <Badge variant="outline" className="text-[10px] bg-emerald-500/10 text-emerald-300 border-emerald-500/30">
                                    {latestLiveBooking.source || "Voice AI"}
                                </Badge>
                            </div>
                            <p className="text-sm font-semibold text-foreground mt-0.5">
                                {latestLiveBooking.caller_name} &bull; {normalizeDateStr(latestLiveBooking.date)} at {latestLiveBooking.time} ({latestLiveBooking.confirmation_id})
                            </p>
                        </div>
                    </div>
                    <div className="flex items-center gap-2">
                        <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => {
                                setSelectedDate(normalizeDateStr(latestLiveBooking.date));
                                setIsSidePanelOpen(true);
                            }}
                            className="text-xs h-8 bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-300 border border-emerald-500/40"
                        >
                            Open Details &rarr;
                        </Button>
                        <Button
                            size="icon"
                            variant="ghost"
                            onClick={() => setLatestLiveBooking(null)}
                            className="h-8 w-8 text-muted-foreground hover:text-foreground"
                        >
                            <X className="h-4 w-4" />
                        </Button>
                    </div>
                </div>
            )}

            <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 border-b border-border/60 pb-5">
                <div>
                    <div className="flex items-center gap-2.5">
                        <div className="w-9 h-9 rounded-lg bg-primary/10 border border-primary/20 flex items-center justify-center text-primary shadow-sm">
                            <CalendarDays className="h-5 w-5" />
                        </div>
                        <h1 className="text-2xl font-bold tracking-tight">
                            Live Calendar & Bookings
                        </h1>
                        <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium border border-emerald-500/30 bg-emerald-500/10 text-emerald-400">
                            <span className="w-2 h-2 rounded-full bg-emerald-500 animate-ping" />
                            <span>Live Sync Active</span>
                        </div>
                    </div>
                    <p className="text-xs text-muted-foreground mt-1.5 max-w-2xl leading-relaxed">
                        Continuous live database synchronisation with 42Voice AI agents, telephony trunks, and manual staff entries.
                    </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                    <Button
                        variant="outline"
                        size="sm"
                        onClick={() => {
                            const next = !soundEnabled;
                            setSoundEnabled(next);
                            if (next) {
                                playChimeSound();
                                toast.success("Audio notifications enabled (chime previewed)");
                            } else {
                                toast.info("Audio notifications muted");
                            }
                        }}
                        className={`h-9 gap-1.5 text-xs ${soundEnabled ? "border-primary/40 bg-primary/5 text-primary" : "text-muted-foreground"}`}
                        title="Toggle sound chime for new bookings"
                    >
                        {soundEnabled ? <Volume2 className="h-4 w-4 text-emerald-400" /> : <VolumeX className="h-4 w-4" />}
                        <span>{soundEnabled ? "Chime On" : "Muted"}</span>
                    </Button>

                    <Button
                        variant="outline"
                        size="sm"
                        onClick={requestBrowserNotificationPermission}
                        className={`h-9 gap-1.5 text-xs ${browserNotificationsGranted ? "border-emerald-500/40 text-emerald-400" : "text-muted-foreground"}`}
                        title="Desktop browser alerts"
                    >
                        {browserNotificationsGranted ? <BellRing className="h-4 w-4 text-emerald-400" /> : <Bell className="h-4 w-4" />}
                        <span>{browserNotificationsGranted ? "Desktop Alert" : "Enable Alerts"}</span>
                    </Button>

                    <Button
                        variant="outline"
                        size="sm"
                        onClick={() => fetchAppointments(false)}
                        disabled={isRefreshing}
                        className="h-9 gap-1.5 text-xs"
                    >
                        <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? "animate-spin text-primary" : ""}`} />
                        <span>Sync Now</span>
                    </Button>

                    <Button
                        size="sm"
                        onClick={() => handleOpenAddModal()}
                        className="h-9 gap-1.5 text-xs shadow-md font-semibold"
                    >
                        <Plus className="h-4 w-4" />
                        Schedule Booking
                    </Button>
                </div>
            </div>

            <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                <Card className="border-border/60 bg-gradient-to-br from-card to-card/60 shadow-sm relative overflow-hidden group hover:border-primary/40 transition-all">
                    <CardHeader className="pb-1.5 flex flex-row items-center justify-between space-y-0">
                        <span className="text-xs uppercase tracking-wider font-semibold text-muted-foreground">
                            Total Bookings
                        </span>
                        <div className="w-7 h-7 rounded-md bg-indigo-500/10 border border-indigo-500/20 flex items-center justify-center text-indigo-400">
                            <CalendarIcon className="h-3.5 w-3.5" />
                        </div>
                    </CardHeader>
                    <CardContent>
                        <div className="text-2xl font-bold tracking-tight text-foreground">{metrics.total}</div>
                        <p className="text-xs text-muted-foreground mt-1 flex items-center gap-1">
                            <span className="font-semibold text-foreground/80">{metrics.voiceCount}</span> via AI &bull;{" "}
                            <span className="font-semibold text-foreground/80">{metrics.manualCount}</span> Manual
                        </p>
                    </CardContent>
                </Card>

                <Card className="border-border/60 bg-gradient-to-br from-card to-card/60 shadow-sm relative overflow-hidden group hover:border-emerald-500/40 transition-all">
                    <CardHeader className="pb-1.5 flex flex-row items-center justify-between space-y-0">
                        <span className="text-xs uppercase tracking-wider font-semibold text-emerald-400">
                            Today&apos;s Slots
                        </span>
                        <div className="w-7 h-7 rounded-md bg-emerald-500/10 border border-emerald-500/20 flex items-center justify-center text-emerald-400">
                            <Clock className="h-3.5 w-3.5" />
                        </div>
                    </CardHeader>
                    <CardContent>
                        <div className="text-2xl font-bold tracking-tight text-emerald-400">{metrics.todayCount}</div>
                        <p className="text-xs text-muted-foreground mt-1">
                            {metrics.todayCount > 0 ? `${metrics.todayCount} scheduled for today` : "No slots today"}
                        </p>
                    </CardContent>
                </Card>

                <Card className="border-border/60 bg-gradient-to-br from-card to-card/60 shadow-sm relative overflow-hidden group hover:border-cyan-500/40 transition-all">
                    <CardHeader className="pb-1.5 flex flex-row items-center justify-between space-y-0">
                        <span className="text-xs uppercase tracking-wider font-semibold text-cyan-400">
                            Voice AI Booked
                        </span>
                        <div className="w-7 h-7 rounded-md bg-cyan-500/10 border border-cyan-500/20 flex items-center justify-center text-cyan-400">
                            <Bot className="h-3.5 w-3.5" />
                        </div>
                    </CardHeader>
                    <CardContent>
                        <div className="text-2xl font-bold tracking-tight text-cyan-400">{metrics.voiceCount}</div>
                        <p className="text-xs text-muted-foreground mt-1">
                            {metrics.voicePercentage}% automated booking rate
                        </p>
                    </CardContent>
                </Card>

                <Card className="border-border/60 bg-gradient-to-br from-card to-card/60 shadow-sm relative overflow-hidden group hover:border-blue-500/40 transition-all">
                    <CardHeader className="pb-1.5 flex flex-row items-center justify-between space-y-0">
                        <span className="text-xs uppercase tracking-wider font-semibold text-blue-400">
                            Confirmed Slots
                        </span>
                        <div className="w-7 h-7 rounded-md bg-blue-500/10 border border-blue-500/20 flex items-center justify-center text-blue-400">
                            <CheckCircle2 className="h-3.5 w-3.5" />
                        </div>
                    </CardHeader>
                    <CardContent>
                        <div className="text-2xl font-bold tracking-tight text-blue-400">{metrics.confirmedCount}</div>
                        <p className="text-xs text-muted-foreground mt-1">
                            {metrics.completedCount} completed &bull; {metrics.cancelledCount} cancelled
                        </p>
                    </CardContent>
                </Card>
            </div>

            <div className="flex flex-col md:flex-row items-center justify-between gap-3 bg-muted/20 p-3 rounded-xl border border-border/50">
                <div className="flex items-center gap-2 w-full md:w-auto flex-1 max-w-md">
                    <div className="relative w-full">
                        <Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
                        <Input
                            placeholder="Search by caller, phone, confirmation ID, notes..."
                            value={searchQuery}
                            onChange={(e) => setSearchQuery(e.target.value)}
                            className="pl-9 h-9 text-xs bg-background/80"
                        />
                    </div>
                </div>

                <div className="flex items-center gap-2 w-full md:w-auto justify-end">
                    <Select value={statusFilter} onValueChange={setStatusFilter}>
                        <SelectTrigger className="w-[140px] h-9 text-xs bg-background/80">
                            <Filter className="w-3.5 h-3.5 mr-1.5 text-muted-foreground" />
                            <SelectValue placeholder="Status" />
                        </SelectTrigger>
                        <SelectContent>
                            <SelectItem value="all">All Statuses</SelectItem>
                            <SelectItem value="confirmed">Confirmed</SelectItem>
                            <SelectItem value="completed">Completed</SelectItem>
                            <SelectItem value="cancelled">Cancelled</SelectItem>
                            <SelectItem value="pending">Pending</SelectItem>
                        </SelectContent>
                    </Select>

                    <div className="flex items-center rounded-lg border border-border bg-background p-0.5">
                        <Button
                            variant={activeView === "month" ? "secondary" : "ghost"}
                            size="sm"
                            onClick={() => setActiveView("month")}
                            className="h-8 px-3 text-xs font-medium"
                        >
                            Month Grid
                        </Button>
                        <Button
                            variant={activeView === "agenda" ? "secondary" : "ghost"}
                            size="sm"
                            onClick={() => setActiveView("agenda")}
                            className="h-8 px-3 text-xs font-medium"
                        >
                            Agenda List
                        </Button>
                    </div>
                </div>
            </div>

            <div className="flex flex-col xl:flex-row gap-6 items-start">
                <div className="flex-1 w-full min-w-0 transition-all duration-300">
                    {activeView === "month" ? (
                        <Card className="border-border/60 shadow-md overflow-hidden bg-card/60 backdrop-blur-sm">
                            <div className="flex items-center justify-between p-4 border-b border-border/50 bg-card/90">
                                <div className="flex items-center gap-3">
                                    <h2 className="text-xl font-bold tracking-tight text-foreground">
                                        {monthNames[month]} {year}
                                    </h2>
                                    <Badge variant="secondary" className="text-xs font-normal border border-border">
                                        {filteredAppointments.length} Bookings Total
                                    </Badge>
                                </div>
                                <div className="flex items-center gap-1.5">
                                    <Button
                                        variant="outline"
                                        size="sm"
                                        onClick={goToToday}
                                        className="h-8 text-xs font-medium hover:bg-primary/10 hover:text-primary"
                                    >
                                        Today
                                    </Button>
                                    <Button
                                        variant="outline"
                                        size="icon"
                                        onClick={prevMonth}
                                        className="h-8 w-8 hover:bg-muted"
                                    >
                                        <ChevronLeft className="h-4 w-4" />
                                    </Button>
                                    <Button
                                        variant="outline"
                                        size="icon"
                                        onClick={nextMonth}
                                        className="h-8 w-8 hover:bg-muted"
                                    >
                                        <ChevronRight className="h-4 w-4" />
                                    </Button>
                                </div>
                            </div>

                            <div className="grid grid-cols-7 border-b border-border/50 bg-muted/30 text-center text-xs font-semibold text-muted-foreground py-2.5">
                                <div>Sun</div>
                                <div>Mon</div>
                                <div>Tue</div>
                                <div>Wed</div>
                                <div>Thu</div>
                                <div>Fri</div>
                                <div>Sat</div>
                            </div>

                            <div className="grid grid-cols-7 auto-rows-fr divide-x divide-y divide-border/30 bg-background/40">
                                {calendarDays.map((d, index) => {
                                    const normCellDate = normalizeDateStr(d.dateStr);
                                    const dayApts = appointmentsByDate[normCellDate] || [];
                                    const isSelected = selectedDate === normCellDate && isSidePanelOpen;

                                    return (
                                        <div
                                            key={`${d.dateStr}-${index}`}
                                            onClick={() => handleDateClick(d.dateStr)}
                                            className={`min-h-[135px] p-2 transition-all cursor-pointer flex flex-col justify-between group hover:bg-accent/40 ${
                                                !d.isCurrentMonth ? "opacity-30 bg-muted/10" : ""
                                            } ${d.isToday ? "bg-primary/[0.04] font-medium" : ""} ${
                                                isSelected ? "ring-2 ring-primary bg-primary/10 shadow-inner" : ""
                                            }`}
                                        >
                                            <div className="flex items-center justify-between mb-1.5">
                                                <span
                                                    className={`inline-flex items-center justify-center text-xs w-6 h-6 rounded-full transition-all ${
                                                        d.isToday
                                                            ? "bg-primary text-primary-foreground font-bold shadow-sm"
                                                            : isSelected
                                                            ? "bg-foreground text-background font-bold"
                                                            : "text-foreground group-hover:text-primary font-semibold"
                                                    }`}
                                                >
                                                    {d.dayNum}
                                                </span>

                                                {dayApts.length > 0 && (
                                                    <span className="text-[11px] font-bold px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-400 border border-emerald-500/30 flex items-center gap-1 shadow-2xs">
                                                        <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
                                                        {dayApts.length} {dayApts.length === 1 ? "Booking" : "Bookings"}
                                                    </span>
                                                )}
                                            </div>

                                            <div className="flex flex-col gap-1.5 overflow-hidden flex-1">
                                                {dayApts.slice(0, 3).map((apt) => {
                                                    const isVoice =
                                                        apt.source?.toLowerCase().includes("voice") ||
                                                        apt.agent_name?.toLowerCase().includes("agent");
                                                    return (
                                                        <div
                                                            key={apt.appointment_uuid}
                                                            onClick={(e) => {
                                                                e.stopPropagation();
                                                                handleDateClick(d.dateStr);
                                                            }}
                                                            className={`text-[11px] p-1.5 rounded-md border text-foreground flex items-center justify-between gap-1 shadow-2xs transition-all hover:scale-[1.02] ${
                                                                apt.status === "confirmed"
                                                                    ? "bg-emerald-950/30 border-emerald-500/40 hover:bg-emerald-950/40"
                                                                    : apt.status === "completed"
                                                                    ? "bg-blue-950/30 border-blue-500/40 hover:bg-blue-950/40"
                                                                    : apt.status === "cancelled"
                                                                    ? "bg-red-950/30 border-red-500/40 opacity-60"
                                                                    : "bg-secondary/70 border-border/60 hover:bg-secondary"
                                                            }`}
                                                        >
                                                            <div className="flex items-center gap-1 min-w-0">
                                                                {isVoice ? (
                                                                    <Bot className="h-3 w-3 text-cyan-400 shrink-0" />
                                                                ) : (
                                                                    <User className="h-3 w-3 text-muted-foreground shrink-0" />
                                                                )}
                                                                <span className="truncate font-semibold text-foreground text-[11px]">
                                                                    {apt.caller_name}
                                                                </span>
                                                            </div>
                                                            <span className="text-[10px] font-mono font-medium text-primary shrink-0">
                                                                {apt.time}
                                                            </span>
                                                        </div>
                                                    );
                                                })}
                                                {dayApts.length > 3 && (
                                                    <span className="text-[10px] text-muted-foreground font-semibold pl-1">
                                                        +{dayApts.length - 3} more
                                                    </span>
                                                )}
                                            </div>

                                            <div className="opacity-0 group-hover:opacity-100 transition-opacity mt-1 flex items-center justify-between pt-1 border-t border-border/20 text-[10px]">
                                                <span className="text-primary font-medium flex items-center gap-0.5">
                                                    Inspect &rarr;
                                                </span>
                                                <button
                                                    type="button"
                                                    onClick={(e) => {
                                                        e.stopPropagation();
                                                        handleOpenAddModal(d.dateStr);
                                                    }}
                                                    className="hover:text-primary font-semibold text-muted-foreground p-0.5"
                                                    title="Quick add booking on this day"
                                                >
                                                    + Book
                                                </button>
                                            </div>
                                        </div>
                                    );
                                })}
                            </div>
                        </Card>
                    ) : (
                        <Card className="border-border/60 shadow-md overflow-hidden bg-card/60 backdrop-blur-sm">
                            <CardHeader className="border-b border-border/50 pb-4 bg-card/80 flex flex-row items-center justify-between">
                                <div>
                                    <CardTitle className="text-lg font-bold">Upcoming & Recent Bookings</CardTitle>
                                    <p className="text-xs text-muted-foreground mt-0.5">
                                        Chronological view of all active customer appointments
                                    </p>
                                </div>
                                <Button size="sm" onClick={() => handleOpenAddModal()} className="h-8 text-xs gap-1 font-semibold">
                                    <Plus className="h-3.5 w-3.5" /> Book Slot
                                </Button>
                            </CardHeader>
                            <CardContent className="p-0">
                                {loading ? (
                                    <div className="py-16 flex flex-col items-center justify-center text-muted-foreground gap-2">
                                        <Loader2 className="h-7 w-7 animate-spin text-primary" />
                                        <span className="text-xs font-medium">Synchronising live appointments...</span>
                                    </div>
                                ) : filteredAppointments.length === 0 ? (
                                    <div className="py-16 text-center text-muted-foreground flex flex-col items-center gap-3">
                                        <AlertCircle className="h-9 w-9 text-muted-foreground/50" />
                                        <p className="text-sm font-medium">No appointments match your search or filter criteria.</p>
                                        <Button size="sm" variant="outline" onClick={() => handleOpenAddModal()}>
                                            Schedule New Appointment
                                        </Button>
                                    </div>
                                ) : (
                                    <div className="divide-y divide-border/40">
                                        {filteredAppointments.map((apt) => {
                                            const isVoice =
                                                apt.source?.toLowerCase().includes("voice") ||
                                                apt.agent_name?.toLowerCase().includes("agent");

                                            return (
                                                <div
                                                    key={apt.appointment_uuid}
                                                    onClick={() => handleDateClick(apt.date)}
                                                    className="p-4 transition-colors hover:bg-muted/30 cursor-pointer flex flex-col sm:flex-row sm:items-center justify-between gap-4"
                                                >
                                                    <div className="flex items-start gap-3.5">
                                                        <div className={`w-10 h-10 rounded-full border flex items-center justify-center shrink-0 ${
                                                            isVoice ? "bg-cyan-500/10 border-cyan-500/30 text-cyan-400" : "bg-primary/10 border-primary/20 text-primary"
                                                        }`}>
                                                            {isVoice ? <Bot className="h-5 w-5" /> : <User className="h-5 w-5" />}
                                                        </div>
                                                        <div>
                                                            <div className="flex items-center gap-2">
                                                                <h3 className="font-semibold text-base text-foreground">
                                                                    {apt.caller_name}
                                                                </h3>
                                                                {renderStatusBadge(apt.status)}
                                                                <Badge variant="secondary" className="text-[10px] font-mono">
                                                                    {apt.source || "Voice AI"}
                                                                </Badge>
                                                            </div>
                                                            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 mt-1 text-xs text-muted-foreground">
                                                                <span className="flex items-center gap-1 font-semibold text-foreground/90">
                                                                    <CalendarIcon className="h-3.5 w-3.5 text-primary" />
                                                                    {normalizeDateStr(apt.date)} at {apt.time}
                                                                </span>
                                                                {apt.caller_phone && (
                                                                    <span className="flex items-center gap-1 font-mono">
                                                                        <Phone className="h-3.5 w-3.5 text-emerald-400" />
                                                                        {apt.caller_phone}
                                                                    </span>
                                                                )}
                                                                {apt.caller_email && (
                                                                    <span className="flex items-center gap-1">
                                                                        <Mail className="h-3.5 w-3.5" />
                                                                        {apt.caller_email}
                                                                    </span>
                                                                )}
                                                            </div>
                                                            {apt.notes && (
                                                                <p className="text-xs text-muted-foreground/90 mt-1.5 line-clamp-1 italic bg-muted/30 px-2 py-0.5 rounded border border-border/30 inline-block">
                                                                    &ldquo;{apt.notes}&rdquo;
                                                                </p>
                                                            )}
                                                        </div>
                                                    </div>

                                                    <div className="flex items-center gap-2 self-end sm:self-center shrink-0">
                                                        <Badge variant="outline" className="text-[11px] font-mono text-primary border-primary/30">
                                                            {apt.confirmation_id}
                                                        </Badge>
                                                        <Button
                                                            variant="ghost"
                                                            size="sm"
                                                            onClick={(e) => {
                                                                e.stopPropagation();
                                                                handleDateClick(apt.date);
                                                            }}
                                                            className="text-xs h-8 text-primary font-medium"
                                                        >
                                                            View Day &rarr;
                                                        </Button>
                                                    </div>
                                                </div>
                                            );
                                        })}
                                    </div>
                                )}
                            </CardContent>
                        </Card>
                    )}
                </div>

                {isSidePanelOpen && (
                    <div className="w-full xl:w-[480px] shrink-0 bg-card border border-border/70 rounded-2xl shadow-xl flex flex-col overflow-hidden animate-in fade-in slide-in-from-right-4 duration-300">
                        <div className="p-4 border-b border-border/60 bg-muted/30 flex items-center justify-between">
                            <div>
                                <div className="flex items-center gap-2">
                                    <h3 className="font-bold text-base text-foreground flex items-center gap-2">
                                        <CalendarIcon className="h-4 w-4 text-primary" />
                                        {selectedDate}
                                    </h3>
                                    <Badge variant="outline" className="text-[11px] font-bold bg-emerald-500/10 text-emerald-400 border-emerald-500/30">
                                        {selectedDateAppointments.length} {selectedDateAppointments.length === 1 ? "Booking" : "Bookings"}
                                    </Badge>
                                </div>
                                <p className="text-xs text-muted-foreground mt-0.5">
                                    All customer appointments scheduled for this day
                                </p>
                            </div>
                            <div className="flex items-center gap-1">
                                <Button
                                    size="sm"
                                    variant="outline"
                                    onClick={() => handleOpenAddModal(selectedDate)}
                                    className="h-8 text-xs font-semibold gap-1"
                                >
                                    <Plus className="h-3.5 w-3.5" /> Book
                                </Button>
                                <Button
                                    variant="ghost"
                                    size="icon"
                                    onClick={() => setIsSidePanelOpen(false)}
                                    className="h-8 w-8 rounded-full hover:bg-muted"
                                >
                                    <X className="h-4 w-4" />
                                </Button>
                            </div>
                        </div>

                        <div className="p-4 space-y-4 max-h-[calc(100vh-280px)] overflow-y-auto">
                            {selectedDateAppointments.length === 0 ? (
                                <div className="p-8 text-center border border-dashed border-border/80 rounded-xl bg-muted/20">
                                    <CalendarDays className="h-8 w-8 text-muted-foreground/50 mx-auto mb-2" />
                                    <p className="text-xs text-muted-foreground font-medium mb-3">
                                        No appointments scheduled on {selectedDate}
                                    </p>
                                    <Button
                                        size="sm"
                                        onClick={() => handleOpenAddModal(selectedDate)}
                                        className="text-xs font-semibold"
                                    >
                                        Schedule on this Day
                                    </Button>
                                </div>
                            ) : (
                                selectedDateAppointments.map((apt, idx) => {
                                    const isVoice =
                                        apt.source?.toLowerCase().includes("voice") ||
                                        apt.agent_name?.toLowerCase().includes("agent");

                                    return (
                                        <Card
                                            key={apt.appointment_uuid}
                                            className="border border-border/80 bg-background/60 shadow-sm rounded-xl overflow-hidden"
                                        >
                                            <div className="p-3.5 border-b border-border/40 bg-muted/20 flex items-center justify-between">
                                                <div className="flex items-center gap-2.5">
                                                    <div className={`w-8 h-8 rounded-lg flex items-center justify-center font-bold text-xs ${
                                                        isVoice ? "bg-cyan-500/15 text-cyan-400 border border-cyan-500/30" : "bg-primary/15 text-primary border border-primary/30"
                                                    }`}>
                                                        #{idx + 1}
                                                    </div>
                                                    <div>
                                                        <h4 className="font-bold text-sm text-foreground">
                                                            {apt.caller_name}
                                                        </h4>
                                                        <div className="flex items-center gap-1.5 text-xs text-primary font-mono font-semibold">
                                                            <Clock className="h-3 w-3" /> {apt.time}
                                                        </div>
                                                    </div>
                                                </div>

                                                <div className="flex flex-col items-end gap-1">
                                                    {renderStatusBadge(apt.status)}
                                                    <Badge variant="secondary" className="text-[10px] font-mono">
                                                        {apt.source || "Voice AI"}
                                                    </Badge>
                                                </div>
                                            </div>

                                            <div className="p-3.5 space-y-2.5 text-xs">
                                                <div className="flex items-center justify-between py-1 border-b border-border/30">
                                                    <span className="text-muted-foreground">Confirmation ID</span>
                                                    <button
                                                        type="button"
                                                        onClick={() => handleCopy(apt.confirmation_id, "Confirmation ID")}
                                                        className="font-mono font-bold text-primary flex items-center gap-1 hover:underline"
                                                    >
                                                        {apt.confirmation_id}
                                                        <Copy className="h-3 w-3" />
                                                    </button>
                                                </div>

                                                {apt.caller_phone && (
                                                    <div className="flex items-center justify-between py-1 border-b border-border/30">
                                                        <span className="text-muted-foreground">Phone Number</span>
                                                        <div className="flex items-center gap-2">
                                                            <a
                                                                href={`tel:${apt.caller_phone}`}
                                                                className="font-mono font-semibold text-emerald-400 hover:underline flex items-center gap-1"
                                                            >
                                                                <Phone className="h-3 w-3" /> {apt.caller_phone}
                                                            </a>
                                                            <button
                                                                type="button"
                                                                onClick={() => handleCopy(apt.caller_phone!, "Phone Number")}
                                                                className="text-muted-foreground hover:text-foreground p-0.5"
                                                                title="Copy phone"
                                                            >
                                                                <Copy className="h-3 w-3" />
                                                            </button>
                                                        </div>
                                                    </div>
                                                )}

                                                {apt.caller_email && (
                                                    <div className="flex items-center justify-between py-1 border-b border-border/30">
                                                        <span className="text-muted-foreground">Email Address</span>
                                                        <span className="font-medium text-foreground">
                                                            {apt.caller_email}
                                                        </span>
                                                    </div>
                                                )}

                                                {apt.notes && (
                                                    <div className="pt-1">
                                                        <span className="text-muted-foreground block mb-1">
                                                            Call Agenda & Notes:
                                                        </span>
                                                        <div className="p-2.5 rounded-lg bg-muted/30 border border-border/50 text-xs text-foreground italic leading-relaxed">
                                                            &ldquo;{apt.notes}&rdquo;
                                                        </div>
                                                    </div>
                                                )}

                                                <div className="pt-2">
                                                    <span className="text-[11px] text-muted-foreground block mb-1 font-semibold">
                                                        Change Status:
                                                    </span>
                                                    <div className="grid grid-cols-3 gap-1.5">
                                                        <Button
                                                            size="sm"
                                                            variant={apt.status === "confirmed" ? "default" : "outline"}
                                                            onClick={() => handleQuickStatusChange(apt.appointment_uuid, "confirmed")}
                                                            className="text-[11px] h-7 font-semibold"
                                                        >
                                                            Confirm
                                                        </Button>
                                                        <Button
                                                            size="sm"
                                                            variant={apt.status === "completed" ? "default" : "outline"}
                                                            onClick={() => handleQuickStatusChange(apt.appointment_uuid, "completed")}
                                                            className="text-[11px] h-7 font-semibold"
                                                        >
                                                            Complete
                                                        </Button>
                                                        <Button
                                                            size="sm"
                                                            variant={apt.status === "cancelled" ? "destructive" : "outline"}
                                                            onClick={() => handleQuickStatusChange(apt.appointment_uuid, "cancelled")}
                                                            className="text-[11px] h-7 font-semibold"
                                                        >
                                                            Cancel
                                                        </Button>
                                                    </div>
                                                </div>

                                                <div className="pt-2 flex items-center gap-2 border-t border-border/40">
                                                    <Button
                                                        variant="outline"
                                                        size="sm"
                                                        onClick={() => handleOpenEditModal(apt)}
                                                        className="flex-1 text-xs font-semibold h-8"
                                                    >
                                                        Edit Details
                                                    </Button>
                                                    <Button
                                                        variant="destructive"
                                                        size="sm"
                                                        onClick={() => handleDeleteAppointment(apt.appointment_uuid)}
                                                        className="text-xs px-3 h-8"
                                                        title="Delete appointment"
                                                    >
                                                        <Trash2 className="h-3.5 w-3.5" />
                                                    </Button>
                                                </div>
                                            </div>
                                        </Card>
                                    );
                                })
                            )}
                        </div>
                    </div>
                )}
            </div>

            <Dialog open={isAddModalOpen} onOpenChange={setIsAddModalOpen}>
                <DialogContent className="sm:max-w-[480px]">
                    <DialogHeader>
                        <DialogTitle>
                            {modalMode === "create" ? "Schedule New Appointment" : "Edit Appointment"}
                        </DialogTitle>
                        <DialogDescription>
                            Create or modify customer booking slots directly in the database.
                        </DialogDescription>
                    </DialogHeader>

                    <div className="grid gap-4 py-4">
                        <div className="grid gap-1.5">
                            <Label htmlFor="name" className="text-xs font-semibold">
                                Caller / Attendee Name *
                            </Label>
                            <Input
                                id="name"
                                placeholder="e.g. Lokesh Tarini"
                                value={formCallerName}
                                onChange={(e) => setFormCallerName(e.target.value)}
                            />
                        </div>

                        <div className="grid grid-cols-2 gap-3">
                            <div className="grid gap-1.5">
                                <Label htmlFor="date" className="text-xs font-semibold">
                                    Date *
                                </Label>
                                <Input
                                    id="date"
                                    type="date"
                                    value={formDate}
                                    onChange={(e) => setFormDate(e.target.value)}
                                />
                            </div>
                            <div className="grid gap-1.5">
                                <Label htmlFor="time" className="text-xs font-semibold">
                                    Time Slot *
                                </Label>
                                <Input
                                    id="time"
                                    placeholder="e.g. 11:00 AM"
                                    value={formTime}
                                    onChange={(e) => setFormTime(e.target.value)}
                                />
                            </div>
                        </div>

                        <div className="grid grid-cols-2 gap-3">
                            <div className="grid gap-1.5">
                                <Label htmlFor="phone" className="text-xs font-semibold">
                                    Phone Number
                                </Label>
                                <Input
                                    id="phone"
                                    placeholder="+91 9381408134"
                                    value={formCallerPhone}
                                    onChange={(e) => setFormCallerPhone(e.target.value)}
                                />
                            </div>
                            <div className="grid gap-1.5">
                                <Label htmlFor="email" className="text-xs font-semibold">
                                    Email
                                </Label>
                                <Input
                                    id="email"
                                    placeholder="caller@example.com"
                                    value={formCallerEmail}
                                    onChange={(e) => setFormCallerEmail(e.target.value)}
                                />
                            </div>
                        </div>

                        <div className="grid gap-1.5">
                            <Label htmlFor="status" className="text-xs font-semibold">
                                Status
                            </Label>
                            <Select value={formStatus} onValueChange={(val) => setFormStatus(val)}>
                                <SelectTrigger id="status">
                                    <SelectValue placeholder="Select Status" />
                                </SelectTrigger>
                                <SelectContent>
                                    <SelectItem value="confirmed">Confirmed</SelectItem>
                                    <SelectItem value="completed">Completed</SelectItem>
                                    <SelectItem value="cancelled">Cancelled</SelectItem>
                                    <SelectItem value="pending">Pending</SelectItem>
                                </SelectContent>
                            </Select>
                        </div>

                        <div className="grid gap-1.5">
                            <Label htmlFor="notes" className="text-xs font-semibold">
                                Meeting Notes / Agenda
                            </Label>
                            <Textarea
                                id="notes"
                                placeholder="Details discussed or requested during the call..."
                                value={formNotes}
                                onChange={(e) => setFormNotes(e.target.value)}
                                rows={3}
                            />
                        </div>
                    </div>

                    <DialogFooter>
                        <Button variant="outline" onClick={() => setIsAddModalOpen(false)}>
                            Cancel
                        </Button>
                        <Button
                            onClick={handleSaveAppointment}
                            disabled={saving || !formCallerName.trim()}
                        >
                            {saving ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                            {modalMode === "create" ? "Save Booking" : "Update Changes"}
                        </Button>
                    </DialogFooter>
                </DialogContent>
            </Dialog>
        </div>
    );
}

