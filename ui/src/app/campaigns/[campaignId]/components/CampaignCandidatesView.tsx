'use client';

import {
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  Code2,
  FileText,
  Loader2,
  Phone,
  Plus,
  RefreshCw,
  Search,
  UserPlus,
  Users,
  XCircle,
} from 'lucide-react';
import React, { useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Textarea } from '@/components/ui/textarea';

export interface CampaignLead {
  id: number;
  campaign_id: number;
  source_uuid: string;
  phone_number: string;
  name: string;
  context_variables: Record<string, unknown>;
  state: 'queued' | 'processing' | 'processed' | 'failed' | string;
  retry_count: number;
  retry_reason?: string | null;
  scheduled_for?: string | null;
  created_at?: string | null;
  claimed_at?: string | null;
  processed_at?: string | null;
  workflow_run_id?: number | null;
  workflow_run_state?: string | null;
  disposition?: string;
  duration_seconds?: number;
}

interface CampaignCandidatesViewProps {
  campaignId: number;
  getAccessToken: () => Promise<string>;
  onCandidateAdded?: () => void;
}

export function CampaignCandidatesView({
  campaignId,
  getAccessToken,
  onCandidateAdded,
}: CampaignCandidatesViewProps) {
  const [leads, setLeads] = useState<CampaignLead[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [page, setPage] = useState(1);
  const [limit] = useState(25);
  const [totalPages, setTotalPages] = useState(1);
  const [isLoading, setIsLoading] = useState(true);

  // Filters
  const [stateFilter, setStateFilter] = useState<string>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const [activeSearch, setActiveSearch] = useState('');

  // Selected lead for detail modal
  const [selectedLead, setSelectedLead] = useState<CampaignLead | null>(null);

  // Add Leads modal state
  const [isAddModalOpen, setIsAddModalOpen] = useState(false);
  const [addMode, setAddMode] = useState<'single' | 'bulk'>('single');
  const [isAdding, setIsAdding] = useState(false);

  // Single lead inputs
  const [singlePhone, setSinglePhone] = useState('');
  const [singleName, setSingleName] = useState('');
  const [singleCustomVars, setSingleCustomVars] = useState('');

  // Bulk input
  const [bulkText, setBulkText] = useState('');

  const fetchLeads = useCallback(async () => {
    setIsLoading(true);
    try {
      const token = await getAccessToken();
      const params = new URLSearchParams({
        page: page.toString(),
        limit: limit.toString(),
      });
      if (stateFilter && stateFilter !== 'all') {
        params.append('state', stateFilter);
      }
      if (activeSearch.trim()) {
        params.append('search', activeSearch.trim());
      }

      const res = await fetch(`/api/v1/campaign/${campaignId}/leads?${params.toString()}`, {
        headers: {
          Authorization: `Bearer ${token}`,
        },
      });

      if (!res.ok) {
        throw new Error('Failed to load campaign leads');
      }

      const data = await res.json();
      setLeads(data.leads || []);
      setTotalCount(data.total_count || 0);
      setTotalPages(data.total_pages || 1);
    } catch (err) {
      console.error(err);
      toast.error('Failed to load campaign candidates');
    } finally {
      setIsLoading(false);
    }
  }, [campaignId, page, limit, stateFilter, activeSearch, getAccessToken]);

  useEffect(() => {
    fetchLeads();
  }, [fetchLeads]);

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setPage(1);
    setActiveSearch(searchQuery);
  };

  const handleClearSearch = () => {
    setSearchQuery('');
    setActiveSearch('');
    setPage(1);
  };

  const handleFilterChange = (status: string) => {
    setStateFilter(status);
    setPage(1);
  };

  // Handle adding single or bulk leads
  const handleAddLeads = async () => {
    let payloadLeads: Array<{ phone_number: string; name?: string; variables?: Record<string, unknown> }> = [];

    if (addMode === 'single') {
      const phone = singlePhone.trim();
      if (!phone) {
        toast.error('Please enter a phone number');
        return;
      }
      let customVars = {};
      if (singleCustomVars.trim()) {
        try {
          customVars = JSON.parse(singleCustomVars.trim());
        } catch {
          toast.error('Invalid JSON in custom variables field');
          return;
        }
      }

      payloadLeads = [
        {
          phone_number: phone,
          name: singleName.trim() || undefined,
          variables: customVars,
        },
      ];
    } else {
      // Bulk parse: lines of "phone, name" or just "phone"
      const lines = bulkText.split('\n').map((l) => l.trim()).filter(Boolean);
      if (lines.length === 0) {
        toast.error('Please enter at least one phone number');
        return;
      }

      for (const line of lines) {
        const parts = line.split(',').map((p) => p.trim());
        const phone = parts[0];
        const name = parts[1] || undefined;
        if (phone) {
          payloadLeads.push({
            phone_number: phone,
            name: name,
          });
        }
      }
    }

    if (payloadLeads.length === 0) {
      toast.error('No valid phone numbers found');
      return;
    }

    setIsAdding(true);
    try {
      const token = await getAccessToken();
      const res = await fetch(`/api/v1/campaign/${campaignId}/leads`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ leads: payloadLeads }),
      });

      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || 'Failed to add leads');
      }

      toast.success(`Successfully added ${payloadLeads.length} contact(s) to campaign`);
      setIsAddModalOpen(false);
      // Reset inputs
      setSinglePhone('');
      setSingleName('');
      setSingleCustomVars('');
      setBulkText('');
      // Refresh list
      fetchLeads();
      onCandidateAdded?.();
    } catch (err: unknown) {
      console.error(err);
      toast.error(err instanceof Error ? err.message : 'Failed to add leads');
    } finally {
      setIsAdding(false);
    }
  };

  const getStatusBadge = (state: string) => {
    switch (state.toLowerCase()) {
      case 'queued':
        return (
          <Badge variant="secondary" className="gap-1 bg-zinc-800 text-zinc-300 border-zinc-700">
            <Clock className="h-3 w-3 text-zinc-400" />
            Queued
          </Badge>
        );
      case 'processing':
        return (
          <Badge variant="outline" className="gap-1 border-blue-500/50 text-blue-400 animate-pulse">
            <Loader2 className="h-3 w-3 animate-spin" />
            Calling...
          </Badge>
        );
      case 'processed':
        return (
          <Badge variant="default" className="gap-1 bg-emerald-600/20 text-emerald-400 border border-emerald-500/30">
            <Check className="h-3 w-3" />
            Processed
          </Badge>
        );
      case 'failed':
        return (
          <Badge variant="destructive" className="gap-1">
            <XCircle className="h-3 w-3" />
            Failed
          </Badge>
        );
      default:
        return <Badge variant="outline">{state}</Badge>;
    }
  };

  const getDispositionBadge = (disp?: string) => {
    if (!disp) return <span className="text-muted-foreground text-xs">—</span>;
    const lower = disp.toLowerCase();
    if (lower.includes('completed') || lower.includes('answered') || lower.includes('xfer')) {
      return (
        <Badge variant="outline" className="text-xs border-emerald-500/40 text-emerald-400 bg-emerald-500/10">
          {disp}
        </Badge>
      );
    }
    if (lower.includes('voicemail')) {
      return (
        <Badge variant="outline" className="text-xs border-amber-500/40 text-amber-400 bg-amber-500/10">
          Voicemail
        </Badge>
      );
    }
    if (lower.includes('busy')) {
      return (
        <Badge variant="outline" className="text-xs border-blue-500/40 text-blue-400 bg-blue-500/10">
          Busy
        </Badge>
      );
    }
    if (lower.includes('no-answer') || lower.includes('no_answer')) {
      return (
        <Badge variant="outline" className="text-xs border-orange-500/40 text-orange-400 bg-orange-500/10">
          No Answer
        </Badge>
      );
    }
    return (
      <Badge variant="outline" className="text-xs">
        {disp}
      </Badge>
    );
  };

  return (
    <div className="space-y-4">
      {/* Top Filter and Actions Bar */}
      <div className="flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 bg-card p-3 rounded-xl border">
        {/* Search Input */}
        <form onSubmit={handleSearchSubmit} className="flex items-center gap-2 flex-1 max-w-md">
          <div className="relative flex-1">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
            <Input
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search phone number, name..."
              className="pl-9 h-9 text-xs"
            />
          </div>
          <Button type="submit" size="sm" variant="secondary" className="h-9 text-xs">
            Search
          </Button>
          {activeSearch && (
            <Button type="button" size="sm" variant="ghost" onClick={handleClearSearch} className="h-9 text-xs">
              Clear
            </Button>
          )}
        </form>

        {/* Right buttons */}
        <div className="flex items-center gap-2">
          {/* Status Quick Filter Chips */}
          <div className="hidden md:flex items-center gap-1 bg-muted/60 p-1 rounded-lg text-xs">
            {['all', 'queued', 'processing', 'processed', 'failed'].map((st) => (
              <button
                key={st}
                type="button"
                onClick={() => handleFilterChange(st)}
                className={`px-2.5 py-1 rounded-md capitalize transition-all ${
                  stateFilter === st
                    ? 'bg-background text-foreground font-medium shadow-xs'
                    : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                {st}
              </button>
            ))}
          </div>

          <Button
            size="sm"
            variant="outline"
            onClick={fetchLeads}
            disabled={isLoading}
            className="h-9"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isLoading ? 'animate-spin' : ''}`} />
          </Button>

          <Button
            size="sm"
            onClick={() => setIsAddModalOpen(true)}
            className="h-9 bg-primary text-primary-foreground hover:bg-primary/90 shadow-sm"
          >
            <UserPlus className="h-3.5 w-3.5 mr-1.5" />
            Add Candidates
          </Button>
        </div>
      </div>

      {/* Candidates Table Card */}
      <Card className="border">
        <CardHeader className="py-4 px-6 border-b">
          <div className="flex items-center justify-between">
            <div>
              <CardTitle className="text-base flex items-center gap-2">
                <Users className="h-4 w-4 text-primary" />
                Campaign Candidates & Leads
              </CardTitle>
              <CardDescription>
                Showing {leads.length} of {totalCount.toLocaleString()} total candidates
              </CardDescription>
            </div>
            {totalCount > 0 && (
              <Badge variant="outline" className="font-mono text-xs">
                Page {page} of {totalPages}
              </Badge>
            )}
          </div>
        </CardHeader>
        <CardContent className="p-0">
          {isLoading && leads.length === 0 ? (
            <div className="py-16 text-center text-sm text-muted-foreground">
              <Loader2 className="h-6 w-6 animate-spin mx-auto mb-2 text-primary" />
              Loading candidates...
            </div>
          ) : leads.length === 0 ? (
            <div className="py-16 text-center">
              <Phone className="h-8 w-8 text-muted-foreground mx-auto mb-2 opacity-50" />
              <p className="text-sm font-medium">No candidates found</p>
              <p className="text-xs text-muted-foreground mt-1 max-w-sm mx-auto">
                {activeSearch || stateFilter !== 'all'
                  ? 'No candidates matched your search criteria.'
                  : 'Add candidates manually or import them to get this campaign started.'}
              </p>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setIsAddModalOpen(true)}
                className="mt-4"
              >
                <Plus className="h-3.5 w-3.5 mr-1.5" />
                Add First Candidate
              </Button>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow className="text-xs font-semibold">
                    <TableHead>Phone Number</TableHead>
                    <TableHead>Name / Lead</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Outcome / Tag</TableHead>
                    <TableHead>Retries</TableHead>
                    <TableHead>Call Duration</TableHead>
                    <TableHead className="text-right">Attributes</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {leads.map((lead) => (
                    <TableRow key={lead.id} className="text-xs hover:bg-muted/30">
                      <TableCell className="font-mono font-medium text-foreground">
                        {lead.phone_number || lead.source_uuid}
                      </TableCell>
                      <TableCell>
                        {lead.name ? (
                          <span className="font-medium">{lead.name}</span>
                        ) : (
                          <span className="text-muted-foreground italic">Unnamed</span>
                        )}
                      </TableCell>
                      <TableCell>{getStatusBadge(lead.state)}</TableCell>
                      <TableCell>{getDispositionBadge(lead.disposition)}</TableCell>
                      <TableCell>
                        {lead.retry_count > 0 ? (
                          <Badge variant="outline" className="text-[10px] font-mono border-amber-500/30 text-amber-500">
                            {lead.retry_count} {lead.retry_count === 1 ? 'retry' : 'retries'}
                          </Badge>
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                      </TableCell>
                      <TableCell>
                        {lead.duration_seconds && lead.duration_seconds > 0 ? (
                          <span className="font-mono text-zinc-300">
                            {Math.round(lead.duration_seconds)}s
                          </span>
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                      </TableCell>
                      <TableCell className="text-right">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => setSelectedLead(lead)}
                          className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground"
                        >
                          <Code2 className="h-3.5 w-3.5 mr-1" />
                          View
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}

          {/* Pagination Controls */}
          {totalPages > 1 && (
            <div className="flex items-center justify-between p-4 border-t text-xs text-muted-foreground">
              <div>
                Showing {(page - 1) * limit + 1} to {Math.min(page * limit, totalCount)} of {totalCount}
              </div>
              <div className="flex items-center gap-1.5">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setPage((p) => Math.max(p - 1, 1))}
                  disabled={page <= 1 || isLoading}
                  className="h-8 px-2.5 text-xs"
                >
                  <ChevronLeft className="h-3.5 w-3.5 mr-1" />
                  Previous
                </Button>
                <span className="px-2 font-mono font-medium text-foreground">
                  {page} / {totalPages}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setPage((p) => Math.min(p + 1, totalPages))}
                  disabled={page >= totalPages || isLoading}
                  className="h-8 px-2.5 text-xs"
                >
                  Next
                  <ChevronRight className="h-3.5 w-3.5 ml-1" />
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Add Candidates Dialog */}
      <Dialog open={isAddModalOpen} onOpenChange={setIsAddModalOpen}>
        <DialogContent className="sm:max-w-[500px]">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <UserPlus className="h-5 w-5 text-primary" />
              Add Candidates to Campaign
            </DialogTitle>
            <DialogDescription>
              Manually append contacts to this campaign. They will be queued for calls according to campaign concurrency.
            </DialogDescription>
          </DialogHeader>

          <Tabs value={addMode} onValueChange={(v) => setAddMode(v as 'single' | 'bulk')} className="w-full mt-2">
            <TabsList className="grid w-full grid-cols-2">
              <TabsTrigger value="single" className="text-xs">Single Contact</TabsTrigger>
              <TabsTrigger value="bulk" className="text-xs">Bulk Paste</TabsTrigger>
            </TabsList>

            <TabsContent value="single" className="space-y-4 pt-3">
              <div className="space-y-1.5">
                <Label htmlFor="single-phone" className="text-xs">
                  Phone Number <span className="text-destructive">*</span>
                </Label>
                <Input
                  id="single-phone"
                  value={singlePhone}
                  onChange={(e) => setSinglePhone(e.target.value)}
                  placeholder="+14155552671"
                  className="text-xs font-mono"
                />
                <p className="text-[11px] text-muted-foreground">
                  Include country code with standard E.164 format (e.g. +1...).
                </p>
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="single-name" className="text-xs">Full Name</Label>
                <Input
                  id="single-name"
                  value={singleName}
                  onChange={(e) => setSingleName(e.target.value)}
                  placeholder="John Doe"
                  className="text-xs"
                />
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="single-vars" className="text-xs">
                  Custom Context Variables (JSON optional)
                </Label>
                <Textarea
                  id="single-vars"
                  value={singleCustomVars}
                  onChange={(e) => setSingleCustomVars(e.target.value)}
                  placeholder='{"account_id": "ACC-9921", "lead_status": "vip"}'
                  rows={3}
                  className="text-xs font-mono"
                />
              </div>
            </TabsContent>

            <TabsContent value="bulk" className="space-y-4 pt-3">
              <div className="space-y-1.5">
                <Label htmlFor="bulk-text" className="text-xs">
                  Paste Phone Numbers (one per line)
                </Label>
                <Textarea
                  id="bulk-text"
                  value={bulkText}
                  onChange={(e) => setBulkText(e.target.value)}
                  placeholder={'+14155552671, John Doe\n+14155552672, Jane Smith\n+14155552673'}
                  rows={6}
                  className="text-xs font-mono"
                />
                <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                  <span>Format: <code>Phone, Name</code> or just <code>Phone</code> per row</span>
                  <span className="font-semibold text-primary">
                    {bulkText.split('\n').filter((l) => l.trim()).length} numbers detected
                  </span>
                </div>
              </div>
            </TabsContent>
          </Tabs>

          <DialogFooter className="mt-4">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setIsAddModalOpen(false)}
              disabled={isAdding}
            >
              Cancel
            </Button>
            <Button
              size="sm"
              onClick={handleAddLeads}
              disabled={isAdding}
            >
              {isAdding ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin mr-1.5" />
                  Adding...
                </>
              ) : (
                'Add to Campaign'
              )}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* View Lead Variables Modal */}
      <Dialog open={!!selectedLead} onOpenChange={(open) => !open && setSelectedLead(null)}>
        <DialogContent className="sm:max-w-[480px]">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <FileText className="h-4 w-4 text-primary" />
              Candidate Details & Context
            </DialogTitle>
            <DialogDescription>
              {selectedLead?.phone_number} {selectedLead?.name ? `(${selectedLead.name})` : ''}
            </DialogDescription>
          </DialogHeader>

          {selectedLead && (
            <div className="space-y-3 py-2 text-xs">
              <div className="grid grid-cols-2 gap-2 p-3 bg-muted/40 rounded-lg border">
                <div>
                  <span className="text-muted-foreground">Status:</span>
                  <div className="mt-0.5">{getStatusBadge(selectedLead.state)}</div>
                </div>
                <div>
                  <span className="text-muted-foreground">Last Disposition:</span>
                  <div className="mt-0.5">{getDispositionBadge(selectedLead.disposition)}</div>
                </div>
                <div>
                  <span className="text-muted-foreground">Retries:</span>
                  <p className="font-medium mt-0.5">{selectedLead.retry_count}</p>
                </div>
                <div>
                  <span className="text-muted-foreground">UUID:</span>
                  <p className="font-mono mt-0.5 truncate text-[11px]">{selectedLead.source_uuid}</p>
                </div>
              </div>

              <div>
                <Label className="text-xs mb-1 block">Context Variables</Label>
                <pre className="p-3 bg-zinc-950 border border-zinc-800 rounded-lg text-zinc-200 font-mono text-[11px] overflow-auto max-h-[200px]">
                  {JSON.stringify(selectedLead.context_variables, null, 2)}
                </pre>
              </div>
            </div>
          )}

          <DialogFooter>
            <Button size="sm" variant="outline" onClick={() => setSelectedLead(null)}>
              Close
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
