'use client';

import {
    Bot,
    Download,
    FileJson,
    FileText,
    Music,
    Pause,
    Play,
    UserRound,
    Volume2,
} from 'lucide-react';
import React, { useEffect, useRef, useState } from 'react';

import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuLabel,
    DropdownMenuSeparator,
    DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Skeleton } from '@/components/ui/skeleton';
import { usePlayback } from '@/context/PlaybackContext';
import { downloadFile, getSignedUrl } from '@/lib/files';
import { cn } from '@/lib/utils';

const WAVEFORM_BAR_COUNT = 96;

function formatTimeMinutes(seconds: number): string {
    if (Number.isNaN(seconds) || seconds < 0) return '00:00';
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    const padMins = String(mins).padStart(2, '0');
    const padSecs = String(secs).padStart(2, '0');
    return `${padMins}:${padSecs}`;
}

function buildWaveformPeaks(audioBuffer: AudioBuffer) {
    const channel = audioBuffer.getChannelData(0);
    const samplesPerBar = Math.max(1, Math.floor(channel.length / WAVEFORM_BAR_COUNT));

    return Array.from({ length: WAVEFORM_BAR_COUNT }, (_, index) => {
        const start = index * samplesPerBar;
        const end = Math.min(start + samplesPerBar, channel.length);
        let sum = 0;

        for (let i = start; i < end; i += 1) {
            sum += channel[i] * channel[i];
        }

        const rms = Math.sqrt(sum / Math.max(1, end - start));
        return Math.max(0.08, Math.min(1, rms * 5));
    });
}

async function loadWaveformPeaks(url: string) {
    try {
        const response = await fetch(url);
        const audioData = await response.arrayBuffer();
        const AudioContextConstructor =
            window.AudioContext ||
            (window as typeof window & { webkitAudioContext?: typeof AudioContext })
                .webkitAudioContext;

        if (!AudioContextConstructor) return null;

        const audioContext = new AudioContextConstructor();
        try {
            const decoded = await audioContext.decodeAudioData(audioData);
            return buildWaveformPeaks(decoded);
        } finally {
            void audioContext.close();
        }
    } catch {
        return null;
    }
}

interface CallPlayerProps {
    recordingUrl?: string | null;
    userRecordingUrl?: string | null;
    botRecordingUrl?: string | null;
    transcriptUrl?: string | null;
    logs?: Record<string, unknown> | null;
}

export function CallPlayer({
    recordingUrl,
    userRecordingUrl,
    botRecordingUrl,
    transcriptUrl,
    logs,
}: CallPlayerProps) {
    const {
        currentTime,
        duration,
        isPlaying,
        playbackRate,
        seekTime,
        seekToTime,
        togglePlay,
        setIsPlaying,
        setPlaybackRate,
        updateTimeline,
        clearSeek,
    } = usePlayback();

    const audioRef = useRef<HTMLAudioElement | null>(null);
    const userAudioRef = useRef<HTMLAudioElement | null>(null);
    const botAudioRef = useRef<HTMLAudioElement | null>(null);

    const [signedUrls, setSignedUrls] = useState<{
        mixed: string | null;
        user: string | null;
        bot: string | null;
    }>({ mixed: null, user: null, bot: null });

    const [peaks, setPeaks] = useState<{ user: number[] | null; bot: number[] | null }>({
        user: null,
        bot: null,
    });

    const [isLoading, setIsLoading] = useState(true);

    const hasAnyAudio = Boolean(recordingUrl || userRecordingUrl || botRecordingUrl);
    const hasSplit = Boolean(userRecordingUrl && botRecordingUrl);

    // Fetch signed URLs & peak data
    useEffect(() => {
        let isActive = true;
        setIsLoading(true);

        async function initUrls() {
            try {
                const [mixedUrl, userUrl, botUrl] = await Promise.all([
                    recordingUrl ? getSignedUrl(recordingUrl, true) : Promise.resolve(null),
                    userRecordingUrl ? getSignedUrl(userRecordingUrl, true) : Promise.resolve(null),
                    botRecordingUrl ? getSignedUrl(botRecordingUrl, true) : Promise.resolve(null),
                ]);

                if (!isActive) return;
                setSignedUrls({ mixed: mixedUrl, user: userUrl, bot: botUrl });

                if (userUrl || botUrl) {
                    const [userPeaks, botPeaks] = await Promise.all([
                        userUrl ? loadWaveformPeaks(userUrl) : Promise.resolve(null),
                        botUrl ? loadWaveformPeaks(botUrl) : Promise.resolve(null),
                    ]);

                    if (isActive) {
                        setPeaks({ user: userPeaks, bot: botPeaks });
                    }
                }
            } catch (err) {
                console.error('Failed to load audio urls:', err);
            } finally {
                if (isActive) setIsLoading(false);
            }
        }

        if (hasAnyAudio) {
            void initUrls();
        } else {
            setIsLoading(false);
        }

        return () => {
            isActive = false;
        };
    }, [recordingUrl, userRecordingUrl, botRecordingUrl, hasAnyAudio]);

    // Handle audio timeline sync
    useEffect(() => {
        const audio = audioRef.current || userAudioRef.current;
        if (!audio) return;

        const onTimeUpdate = () => {
            updateTimeline(audio.currentTime, audio.duration || duration);
        };

        const onLoadedMetadata = () => {
            updateTimeline(audio.currentTime, audio.duration);
        };

        const onEnded = () => {
            setIsPlaying(false);
        };

        audio.addEventListener('timeupdate', onTimeUpdate);
        audio.addEventListener('loadedmetadata', onLoadedMetadata);
        audio.addEventListener('ended', onEnded);

        return () => {
            audio.removeEventListener('timeupdate', onTimeUpdate);
            audio.removeEventListener('loadedmetadata', onLoadedMetadata);
            audio.removeEventListener('ended', onEnded);
        };
    }, [updateTimeline, setIsPlaying, duration]);

    // Handle external seeks from Transcript or scrubber
    useEffect(() => {
        if (seekTime === null) return;

        if (audioRef.current) {
            audioRef.current.currentTime = seekTime;
        }
        if (userAudioRef.current) {
            userAudioRef.current.currentTime = seekTime;
        }
        if (botAudioRef.current) {
            botAudioRef.current.currentTime = seekTime;
        }
        clearSeek();
    }, [seekTime, clearSeek]);

    // Handle Playback rate changes
    useEffect(() => {
        if (audioRef.current) audioRef.current.playbackRate = playbackRate;
        if (userAudioRef.current) userAudioRef.current.playbackRate = playbackRate;
        if (botAudioRef.current) botAudioRef.current.playbackRate = playbackRate;
    }, [playbackRate]);

    // Play/pause controls
    useEffect(() => {
        const mainAudio = audioRef.current;
        const userAudio = userAudioRef.current;
        const botAudio = botAudioRef.current;

        if (isPlaying) {
            if (mainAudio) {
                void mainAudio.play().catch(() => setIsPlaying(false));
            } else {
                if (userAudio) void userAudio.play().catch(() => {});
                if (botAudio) void botAudio.play().catch(() => {});
            }
        } else {
            mainAudio?.pause();
            userAudio?.pause();
            botAudio?.pause();
        }
    }, [isPlaying, setIsPlaying]);

    // Spacebar shortcut to play/pause
    useEffect(() => {
        const handleKeyDown = (e: KeyboardEvent) => {
            if (e.code === 'Space' && (e.target as HTMLElement)?.tagName !== 'INPUT' && (e.target as HTMLElement)?.tagName !== 'TEXTAREA') {
                e.preventDefault();
                togglePlay();
            }
        };

        window.addEventListener('keydown', handleKeyDown);
        return () => window.removeEventListener('keydown', handleKeyDown);
    }, [togglePlay]);

    const handleScrub = (e: React.ChangeEvent<HTMLInputElement>) => {
        const nextTime = parseFloat(e.target.value);
        seekToTime(nextTime);
    };

    const handleDownloadJsonTranscript = () => {
        if (!logs) return;
        const jsonStr = JSON.stringify(logs, null, 2);
        const blob = new Blob([jsonStr], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `transcript-run-${Date.now()}.json`;
        a.click();
        URL.revokeObjectURL(url);
    };

    if (isLoading) {
        return (
            <Card className="border border-border">
                <CardHeader className="pb-2">
                    <Skeleton className="h-5 w-36" />
                </CardHeader>
                <CardContent className="space-y-4">
                    <Skeleton className="h-28 w-full rounded-lg" />
                    <div className="flex items-center justify-between">
                        <Skeleton className="h-10 w-10 rounded-full" />
                        <Skeleton className="h-8 w-48" />
                    </div>
                </CardContent>
            </Card>
        );
    }

    if (!hasAnyAudio) {
        return (
            <Card className="border border-border bg-card">
                <CardContent className="flex flex-col items-center justify-center p-8 text-center">
                    <div className="flex h-12 w-12 items-center justify-center rounded-full bg-muted text-muted-foreground mb-3">
                        <Music className="h-6 w-6" />
                    </div>
                    <p className="text-sm font-semibold text-foreground">No audio recording available</p>
                    <p className="text-xs text-muted-foreground mt-1 max-w-sm">
                        Audio recording was not captured for this call session or was disabled in agent settings.
                    </p>
                </CardContent>
            </Card>
        );
    }

    const progressPercent = duration > 0 ? Math.min(100, (currentTime / duration) * 100) : 0;
    const activeAudioUrl = signedUrls.mixed || signedUrls.user || signedUrls.bot;

    return (
        <Card className="border border-border bg-card shadow-sm overflow-hidden">
            {/* HTML Audio Elements */}
            {signedUrls.mixed ? (
                <audio ref={audioRef} src={signedUrls.mixed} preload="metadata" className="hidden" />
            ) : (
                <>
                    {signedUrls.user && <audio ref={userAudioRef} src={signedUrls.user} preload="metadata" className="hidden" />}
                    {signedUrls.bot && <audio ref={botAudioRef} src={signedUrls.bot} preload="metadata" className="hidden" />}
                </>
            )}

            <CardHeader className="flex flex-row items-center justify-between pb-3 pt-4 px-5">
                <div className="flex items-center gap-2">
                    <CardTitle className="text-base font-semibold">Call Audio</CardTitle>
                    {hasSplit && (
                        <div className="flex items-center gap-3 text-xs font-medium ml-2">
                            <span className="inline-flex items-center gap-1 text-sky-500">
                                <UserRound className="h-3.5 w-3.5" /> User
                            </span>
                            <span className="inline-flex items-center gap-1 text-emerald-500">
                                <Bot className="h-3.5 w-3.5" /> Bot
                            </span>
                        </div>
                    )}
                </div>

                {/* Download Menu */}
                <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                        <Button variant="outline" size="sm" className="h-8 gap-1.5 text-xs font-medium" aria-label="Download audio recordings and transcripts">
                            <Download className="h-3.5 w-3.5" />
                            Download
                        </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="w-48">
                        <DropdownMenuLabel className="text-xs">Audio Files</DropdownMenuLabel>
                        {recordingUrl && (
                            <DropdownMenuItem onClick={() => downloadFile(recordingUrl)} className="text-xs cursor-pointer">
                                <Volume2 className="mr-2 h-4 w-4" /> Mixed Recording
                            </DropdownMenuItem>
                        )}
                        {userRecordingUrl && (
                            <DropdownMenuItem onClick={() => downloadFile(userRecordingUrl)} className="text-xs cursor-pointer">
                                <UserRound className="mr-2 h-4 w-4 text-sky-500" /> User Track
                            </DropdownMenuItem>
                        )}
                        {botRecordingUrl && (
                            <DropdownMenuItem onClick={() => downloadFile(botRecordingUrl)} className="text-xs cursor-pointer">
                                <Bot className="mr-2 h-4 w-4 text-emerald-500" /> Bot Track
                            </DropdownMenuItem>
                        )}
                        <DropdownMenuSeparator />
                        <DropdownMenuLabel className="text-xs">Transcripts</DropdownMenuLabel>
                        {transcriptUrl && (
                            <DropdownMenuItem onClick={() => downloadFile(transcriptUrl)} className="text-xs cursor-pointer">
                                <FileText className="mr-2 h-4 w-4" /> Text (.txt)
                            </DropdownMenuItem>
                        )}
                        {logs && (
                            <DropdownMenuItem onClick={handleDownloadJsonTranscript} className="text-xs cursor-pointer">
                                <FileJson className="mr-2 h-4 w-4" /> JSON (.json)
                            </DropdownMenuItem>
                        )}
                    </DropdownMenuContent>
                </DropdownMenu>
            </CardHeader>

            <CardContent className="space-y-4 px-5 pb-5">
                {/* Waveform & Scrubber Container */}
                <div className="relative h-32 w-full overflow-hidden rounded-xl border border-border/80 bg-muted/40 p-2">
                    {/* Upper Lane: User peaks */}
                    <div className="absolute left-3 right-3 top-3 bottom-1/2 flex items-end gap-0.5 opacity-80">
                        {(peaks.user || Array(WAVEFORM_BAR_COUNT).fill(0.2)).map((peak, idx) => (
                            <span
                                key={`user-${idx}`}
                                className="min-h-[2px] flex-1 rounded-full bg-sky-500 transition-all duration-75"
                                style={{ height: `${Math.round(peak * 100)}%` }}
                            />
                        ))}
                    </div>

                    <div className="absolute left-3 right-3 top-1/2 h-px bg-border/60" />

                    {/* Lower Lane: Bot peaks */}
                    <div className="absolute left-3 right-3 top-1/2 bottom-3 flex items-start gap-0.5 opacity-80">
                        {(peaks.bot || Array(WAVEFORM_BAR_COUNT).fill(0.2)).map((peak, idx) => (
                            <span
                                key={`bot-${idx}`}
                                className="min-h-[2px] flex-1 rounded-full bg-emerald-500 transition-all duration-75"
                                style={{ height: `${Math.round(peak * 100)}%` }}
                            />
                        ))}
                    </div>

                    {/* Draggable Playhead Scrubber */}
                    <input
                        type="range"
                        min={0}
                        max={duration || 100}
                        step={0.1}
                        value={currentTime}
                        onChange={handleScrub}
                        aria-label="Audio timeline progress"
                        className="absolute inset-0 h-full w-full cursor-pointer opacity-0 z-20"
                    />

                    {/* Visual Scrubber Line */}
                    <div
                        className="pointer-events-none absolute top-0 bottom-0 w-0.5 bg-foreground z-10 shadow-sm"
                        style={{ left: `${progressPercent}%` }}
                    />
                </div>

                {/* Player Toolbar: Play/Pause, Time, Speed */}
                <div className="flex flex-wrap items-center justify-between gap-4 pt-1">
                    <div className="flex items-center gap-3">
                        <Button
                            type="button"
                            size="icon"
                            variant={isPlaying ? 'default' : 'outline'}
                            onClick={togglePlay}
                            disabled={!activeAudioUrl}
                            aria-label={isPlaying ? 'Pause audio' : 'Play audio'}
                            className="h-10 w-10 shrink-0 rounded-full"
                        >
                            {isPlaying ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4 ml-0.5" />}
                        </Button>

                        <div className="flex items-center gap-1.5 font-mono text-xs font-semibold text-foreground">
                            <span>{formatTimeMinutes(currentTime)}</span>
                            <span className="text-muted-foreground">/</span>
                            <span className="text-muted-foreground">{formatTimeMinutes(duration)}</span>
                        </div>
                    </div>

                    {/* Speed Selector */}
                    <div className="flex items-center gap-1">
                        <span className="text-xs font-medium text-muted-foreground mr-1">Speed:</span>
                        {[1, 1.25, 1.5, 2].map((rate) => (
                            <Button
                                key={rate}
                                type="button"
                                variant={playbackRate === rate ? 'secondary' : 'ghost'}
                                size="sm"
                                onClick={() => setPlaybackRate(rate)}
                                aria-label={`Set playback speed to ${rate}x`}
                                className={cn(
                                    'h-7 px-2 text-xs font-mono font-semibold',
                                    playbackRate === rate ? 'bg-muted text-foreground' : 'text-muted-foreground'
                                )}
                            >
                                {rate}x
                            </Button>
                        ))}
                    </div>
                </div>
            </CardContent>
        </Card>
    );
}
