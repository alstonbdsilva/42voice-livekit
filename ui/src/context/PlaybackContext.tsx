'use client';

import React, { createContext, ReactNode,useCallback, useContext, useState } from 'react';

interface PlaybackContextType {
    currentTime: number;
    duration: number;
    isPlaying: boolean;
    playbackRate: number;
    seekTime: number | null; // Trigger for audio player to seek
    seekToTime: (time: number) => void;
    togglePlay: () => void;
    setIsPlaying: (playing: boolean) => void;
    setPlaybackRate: (rate: number) => void;
    updateTimeline: (currentTime: number, duration: number) => void;
    clearSeek: () => void;
}

const PlaybackContext = createContext<PlaybackContextType | undefined>(undefined);

export function PlaybackProvider({ children }: { children: ReactNode }) {
    const [currentTime, setCurrentTime] = useState<number>(0);
    const [duration, setDuration] = useState<number>(0);
    const [isPlaying, setIsPlaying] = useState<boolean>(false);
    const [playbackRate, setPlaybackRate] = useState<number>(1);
    const [seekTime, setSeekTime] = useState<number | null>(null);

    const seekToTime = useCallback((time: number) => {
        setSeekTime(time);
        setCurrentTime(time);
    }, []);

    const clearSeek = useCallback(() => {
        setSeekTime(null);
    }, []);

    const togglePlay = useCallback(() => {
        setIsPlaying((prev) => !prev);
    }, []);

    const updateTimeline = useCallback((time: number, dur: number) => {
        setCurrentTime(time);
        if (dur > 0 && dur !== duration) {
            setDuration(dur);
        }
    }, [duration]);

    return (
        <PlaybackContext.Provider
            value={{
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
            }}
        >
            {children}
        </PlaybackContext.Provider>
    );
}

export function usePlayback() {
    const context = useContext(PlaybackContext);
    if (!context) {
        throw new Error('usePlayback must be used within a PlaybackProvider');
    }
    return context;
}
