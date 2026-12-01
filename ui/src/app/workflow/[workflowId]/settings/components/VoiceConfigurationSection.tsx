"use client";

import { AudioLines, Check, Info, Loader2, Pause, Play, Search } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { getAgentVoicesApiV1UserConfigurationsAgentVoicesGet } from "@/client/sdk.gen";
import type { AgentVoice } from "@/client/types.gen";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { useUnsavedChanges } from "@/context/UnsavedChangesContext";
import { detailFromError } from "@/lib/apiError";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";
import type { WorkflowConfigurations } from "@/types/workflow-configurations";

const MIN_SPEED = 0.7;
const MAX_SPEED = 1.2;

const MODES = [
    { value: "default", title: "Default voice", text: "Use the platform's standard voice setup." },
    { value: "elevenlabs", title: "ElevenLabs voice", text: "Pick a voice from the ElevenLabs library and listen first." },
];

interface VoiceConfigurationSectionProps {
    workflowConfigurations: WorkflowConfigurations;
    workflowName: string;
    onSave: (configurations: WorkflowConfigurations, workflowName: string) => Promise<void>;
    /** Shown after saving, e.g. "Publish the agent to apply the changes." */
    publishReminder: string;
}

function describe(voice: AgentVoice): string {
    return [voice.gender, voice.accent, voice.language, voice.category].filter(Boolean).join(" · ");
}

export function VoiceConfigurationSection({
    workflowConfigurations,
    workflowName,
    onSave,
    publishReminder,
}: VoiceConfigurationSectionProps) {
    const { user, loading: authLoading } = useAuth();
    const saved = workflowConfigurations.agent_voice ?? null;
    const savedId = saved?.voice_id ?? "";
    const savedSpeed = saved?.speed ?? 1;

    const [useCustom, setUseCustom] = useState(Boolean(saved));
    const [voiceId, setVoiceId] = useState(savedId);
    const [speed, setSpeed] = useState(savedSpeed);
    const [gender, setGender] = useState("");
    const [search, setSearch] = useState("");
    const [voices, setVoices] = useState<AgentVoice[]>([]);
    const [available, setAvailable] = useState(true);
    const [loading, setLoading] = useState(true);
    const [loadError, setLoadError] = useState<string | null>(null);
    const [playing, setPlaying] = useState<string | null>(null);
    const [isSaving, setIsSaving] = useState(false);
    const audio = useRef<HTMLAudioElement | null>(null);
    const hasFetched = useRef(false);

    const isDirty = useCustom
        ? voiceId !== savedId || (Boolean(voiceId) && speed !== savedSpeed)
        : Boolean(saved);
    useUnsavedChanges("voice", isDirty);

    const loadVoices = useCallback(async () => {
        setLoading(true);
        setLoadError(null);
        try {
            const response = await getAgentVoicesApiV1UserConfigurationsAgentVoicesGet();
            if (response.error) {
                setLoadError(detailFromError(response.error, "Failed to load voices"));
            } else if (response.data) {
                setAvailable(response.data.available);
                setVoices(response.data.voices);
            }
        } catch {
            setLoadError("Failed to load voices");
        } finally {
            setLoading(false);
        }
    }, []);

    useEffect(() => {
        if (authLoading || !user || hasFetched.current) return;
        hasFetched.current = true;
        loadVoices();
    }, [authLoading, user, loadVoices]);

    useEffect(() => () => audio.current?.pause(), []);

    const togglePreview = (voice: AgentVoice) => {
        audio.current?.pause();
        if (playing === voice.voice_id || !voice.preview_url) {
            setPlaying(null);
            return;
        }
        const next = new Audio(voice.preview_url);
        audio.current = next;
        next.onended = () => setPlaying(null);
        setPlaying(voice.voice_id);
        next.play().catch(() => {
            setPlaying(null);
            toast.error("Could not play the preview");
        });
    };

    const filtered = useMemo(() => {
        const term = search.trim().toLowerCase();
        return voices.filter(
            (v) => (!gender || v.gender === gender) && `${v.name} ${describe(v)}`.toLowerCase().includes(term),
        );
    }, [voices, search, gender]);

    const selected = voices.find((v) => v.voice_id === voiceId);
    const selectedName = selected?.name ?? (voiceId === savedId ? saved?.voice_name : null) ?? voiceId;

    const handleSave = async () => {
        const next: WorkflowConfigurations = { ...workflowConfigurations };
        if (useCustom) {
            next.agent_voice = {
                provider: "elevenlabs",
                voice_id: voiceId,
                voice_name: selectedName,
                speed,
            };
        } else {
            delete next.agent_voice;
        }
        setIsSaving(true);
        try {
            await onSave(next, workflowName);
            toast.success(`Voice saved. ${publishReminder}`);
        } catch (err) {
            toast.error(err instanceof Error ? err.message : "Failed to save the voice");
        } finally {
            setIsSaving(false);
        }
    };

    const genders = useMemo(
        () => [...new Set(voices.map((v) => v.gender).filter((g): g is string => Boolean(g)))].sort(),
        [voices],
    );

    return (
        <Card id="voice-configuration">
            <CardHeader>
                <CardTitle className="flex items-center gap-2 text-base">
                    <AudioLines className="h-4 w-4" />
                    Voice Configuration
                </CardTitle>
                <CardDescription>Choose the voice this agent speaks with. Other agents are not affected.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-5">
                <RadioGroup
                    value={useCustom ? "elevenlabs" : "default"}
                    onValueChange={(value) => setUseCustom(value === "elevenlabs")}
                    className="grid gap-3 sm:grid-cols-2"
                >
                    {MODES.map((mode) => {
                        const active = mode.value === (useCustom ? "elevenlabs" : "default");
                        return (
                            <Label
                                key={mode.value}
                                htmlFor={`voice-${mode.value}`}
                                className={cn(
                                    "flex cursor-pointer items-start gap-3 rounded-lg border p-4 font-normal transition-colors",
                                    active ? "border-primary bg-primary/10" : "hover:bg-muted/50",
                                )}
                            >
                                <RadioGroupItem
                                    value={mode.value}
                                    id={`voice-${mode.value}`}
                                    aria-label={mode.title}
                                    className="mt-0.5"
                                />
                                <span className="space-y-1">
                                    <span className="block text-sm font-medium">{mode.title}</span>
                                    <span className="block text-xs leading-relaxed text-muted-foreground">{mode.text}</span>
                                </span>
                            </Label>
                        );
                    })}
                </RadioGroup>

                {useCustom && loading && (
                    <p className="flex items-center justify-center gap-2 rounded-lg border border-dashed p-8 text-sm text-muted-foreground">
                        <Loader2 className="h-4 w-4 animate-spin" /> Loading voices
                    </p>
                )}

                {useCustom && !loading && loadError && (
                    <div className="flex items-center justify-between gap-3 rounded-lg border border-destructive/40 bg-destructive/10 px-4 py-3 text-sm text-destructive">
                        <span>{loadError}</span>
                        <Button type="button" variant="outline" size="sm" onClick={loadVoices}>
                            Retry
                        </Button>
                    </div>
                )}

                {useCustom && !loading && !loadError && !available && (
                    <p className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
                        ElevenLabs voices are not set up on this server. Ask your administrator to add the ElevenLabs API key.
                    </p>
                )}

                {useCustom && !loading && !loadError && available && (
                    <div className="space-y-4">
                        <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
                            <div className="relative flex-1">
                                <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                                <Input
                                    aria-label="Search voices"
                                    placeholder="Search by name or accent"
                                    className="pl-9"
                                    value={search}
                                    onChange={(e) => setSearch(e.target.value)}
                                />
                            </div>
                            {genders.length > 1 && (
                                <div className="flex gap-1.5" role="group" aria-label="Filter by gender">
                                    {["", ...genders].map((value) => (
                                        <Button
                                            key={value || "all"}
                                            type="button"
                                            size="sm"
                                            variant={gender === value ? "default" : "outline"}
                                            className="capitalize"
                                            aria-pressed={gender === value}
                                            onClick={() => setGender(value)}
                                        >
                                            {value || "All"}
                                        </Button>
                                    ))}
                                </div>
                            )}
                        </div>

                        <p className="text-xs text-muted-foreground">
                            Selected: <span className="font-medium text-foreground">{voiceId ? selectedName : "none"}</span>
                            <span className="float-right">
                                {filtered.length} {filtered.length === 1 ? "voice" : "voices"}
                            </span>
                        </p>

                        {filtered.length === 0 ? (
                            <p className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">
                                No voices found
                            </p>
                        ) : (
                            <ul className="grid max-h-[22rem] gap-2 overflow-y-auto pr-1 md:grid-cols-2">
                                {filtered.map((voice) => {
                                    const isSelected = voice.voice_id === voiceId;
                                    const isPlaying = playing === voice.voice_id;
                                    return (
                                        <li
                                            key={voice.voice_id}
                                            className={cn(
                                                "flex items-center gap-3 rounded-lg border p-3 transition-colors",
                                                isSelected ? "border-primary bg-primary/10" : "hover:bg-muted/50",
                                            )}
                                        >
                                            {voice.preview_url ? (
                                                <Button
                                                    type="button"
                                                    variant={isPlaying ? "default" : "outline"}
                                                    size="icon"
                                                    className="h-9 w-9 shrink-0 rounded-full"
                                                    aria-label={`${isPlaying ? "Stop" : "Preview"} ${voice.name}`}
                                                    onClick={() => togglePreview(voice)}
                                                >
                                                    {isPlaying ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
                                                </Button>
                                            ) : (
                                                <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border text-sm font-medium">
                                                    {voice.name.charAt(0).toUpperCase()}
                                                </span>
                                            )}
                                            <button
                                                type="button"
                                                className="flex min-w-0 flex-1 items-center gap-2 text-left"
                                                aria-pressed={isSelected}
                                                onClick={() => setVoiceId(voice.voice_id)}
                                            >
                                                <span className="min-w-0 flex-1">
                                                    <span className="block truncate text-sm font-medium">{voice.name}</span>
                                                    <span className="block truncate text-xs capitalize text-muted-foreground">
                                                        {describe(voice)}
                                                    </span>
                                                </span>
                                                {isSelected && <Check className="h-4 w-4 shrink-0 text-primary" />}
                                            </button>
                                        </li>
                                    );
                                })}
                            </ul>
                        )}

                        <div className="space-y-2 rounded-lg border p-4">
                            <div className="flex items-center justify-between">
                                <Label htmlFor="voice-speed">Speaking speed</Label>
                                <span className="text-sm font-medium tabular-nums">{speed.toFixed(2)}x</span>
                            </div>
                            <input
                                id="voice-speed"
                                type="range"
                                min={MIN_SPEED}
                                max={MAX_SPEED}
                                step={0.05}
                                className="w-full cursor-pointer accent-primary"
                                value={speed}
                                onChange={(e) => setSpeed(Number(e.target.value))}
                            />
                            <div className="flex justify-between text-xs text-muted-foreground">
                                <span>Slower</span>
                                <span>Normal is 1.00x</span>
                                <span>Faster</span>
                            </div>
                        </div>
                    </div>
                )}

                {useCustom && (
                    <div className="flex gap-2 rounded-lg bg-muted/40 p-3 text-xs leading-relaxed text-muted-foreground">
                        <Info className="mt-0.5 h-4 w-4 shrink-0" />
                        <p>
                            Replies can start a little later than with a speech-to-speech model, so make a test call before going
                            live. If this agent hands calls to another agent, give that agent a voice too.
                        </p>
                    </div>
                )}
            </CardContent>
            <CardFooter className="justify-end gap-3 border-t pt-6">
                {isDirty && <span className="text-xs text-muted-foreground">Unsaved changes</span>}
                <Button onClick={handleSave} disabled={isSaving || !isDirty || (useCustom && !voiceId)}>
                    {isSaving ? "Saving..." : "Save Voice"}
                </Button>
            </CardFooter>
        </Card>
    );
}
