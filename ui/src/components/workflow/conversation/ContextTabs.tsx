'use client';

import { Check, Code2, Copy, Database } from 'lucide-react';
import React, { useState } from 'react';
import { toast } from 'sonner';

import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { copyTextToClipboard } from '@/lib/clipboard';

interface ContextTabsProps {
    initialContext: Record<string, unknown> | null;
    gatheredContext: Record<string, unknown> | null;
    rawPayload?: Record<string, unknown> | null;
}

function JsonDisplay({ data, title }: { data: Record<string, unknown> | null; title: string }) {
    const [copied, setCopied] = useState(false);

    const handleCopy = async () => {
        if (!data) return;
        try {
            await copyTextToClipboard(JSON.stringify(data, null, 2));
            setCopied(true);
            toast.success(`Copied ${title}`);
            setTimeout(() => setCopied(false), 2000);
        } catch {
            toast.error(`Failed to copy ${title}`);
        }
    };

    if (!data || Object.keys(data).length === 0) {
        return (
            <div className="flex flex-col items-center justify-center p-8 text-center text-muted-foreground border border-dashed rounded-lg bg-muted/20">
                <Database className="h-6 w-6 mb-2 opacity-50" />
                <p className="text-sm font-medium">No {title.toLowerCase()} available</p>
            </div>
        );
    }

    return (
        <div className="relative group">
            <div className="absolute right-3 top-3 z-10">
                <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    onClick={handleCopy}
                    aria-label={`Copy ${title} JSON`}
                    className="h-7 gap-1.5 text-xs font-medium bg-background/80 backdrop-blur-xs border border-border shadow-xs hover:bg-background"
                >
                    {copied ? <Check className="h-3.5 w-3.5 text-emerald-500" /> : <Copy className="h-3.5 w-3.5" />}
                    {copied ? 'Copied' : 'Copy'}
                </Button>
            </div>
            <pre className="font-mono text-xs bg-muted/40 p-4 rounded-xl border border-border overflow-x-auto whitespace-pre-wrap break-words max-h-96 text-foreground leading-relaxed">
                {JSON.stringify(data, null, 2)}
            </pre>
        </div>
    );
}

export function ContextTabs({
    initialContext,
    gatheredContext,
    rawPayload,
}: ContextTabsProps) {
    const rawData = rawPayload || {
        initial_context: initialContext,
        gathered_context: gatheredContext,
    };

    return (
        <Card className="border border-border bg-card shadow-sm overflow-hidden">
            <CardContent className="p-4 sm:p-5">
                <Tabs defaultValue="initial" className="w-full">
                    <div className="flex items-center justify-between pb-3 border-b border-border/60 mb-4">
                        <div className="flex items-center gap-2">
                            <Code2 className="h-4 w-4 text-primary" />
                            <span className="text-sm font-semibold text-foreground">Session Context</span>
                        </div>
                        <TabsList className="h-8 bg-muted p-0.5">
                            <TabsTrigger value="initial" className="text-xs px-3 h-7">
                                Initial Context
                            </TabsTrigger>
                            <TabsTrigger value="gathered" className="text-xs px-3 h-7">
                                Gathered Context
                            </TabsTrigger>
                            <TabsTrigger value="raw" className="text-xs px-3 h-7">
                                Raw
                            </TabsTrigger>
                        </TabsList>
                    </div>

                    <TabsContent value="initial" className="mt-0">
                        <JsonDisplay data={initialContext} title="Initial Context" />
                    </TabsContent>

                    <TabsContent value="gathered" className="mt-0">
                        <JsonDisplay data={gatheredContext} title="Gathered Context" />
                    </TabsContent>

                    <TabsContent value="raw" className="mt-0">
                        <JsonDisplay data={rawData} title="Raw Payload" />
                    </TabsContent>
                </Tabs>
            </CardContent>
        </Card>
    );
}
