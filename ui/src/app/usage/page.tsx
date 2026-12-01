"use client";

import { ArrowLeft, Calendar, CheckSquare, Download, ExternalLink, Filter, Hash, Radio, Search, Tag, X } from 'lucide-react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useId, useState } from 'react';
import { type ITimezoneOption } from 'react-timezone-select';
import { toast } from 'sonner';

import { downloadUsageRunsReportApiV1OrganizationsUsageRunsReportGet, getDailyUsageBreakdownApiV1OrganizationsUsageDailyBreakdownGet, getUsageHistoryApiV1OrganizationsUsageRunsGet } from '@/client/sdk.gen';
import type { DailyUsageBreakdownResponse, UsageHistoryResponse, WorkflowRunUsageResponse } from '@/client/types.gen';
import { CallTypeCell } from '@/components/CallTypeCell';
import { DailyUsageTable } from '@/components/DailyUsageTable';
import { DateRangeFilter } from '@/components/filters/DateRangeFilter';
import { MultiSelectFilter } from '@/components/filters/MultiSelectFilter';
import { NumberFilter } from '@/components/filters/NumberFilter';
import { NumberRangeFilter } from '@/components/filters/NumberRangeFilter';
import { RadioFilter } from '@/components/filters/RadioFilter';
import { TagInputFilter } from '@/components/filters/TagInputFilter';
import { TextFilter } from '@/components/filters/TextFilter';
import { MediaPreviewButton, MediaPreviewDialog } from '@/components/MediaPreviewDialog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import {
    DropdownMenu,
    DropdownMenuContent,
    DropdownMenuItem,
    DropdownMenuLabel,
    DropdownMenuSeparator,
    DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Input } from '@/components/ui/input';
import { Pagination, PaginationContent, PaginationEllipsis, PaginationItem, PaginationLink, PaginationNext, PaginationPrevious } from '@/components/ui/pagination';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { PageHeader } from '@/context/HeaderContext';
import { useUserConfig } from '@/context/UserConfigContext';
import { useAuth } from '@/lib/auth';
import { usageFilterAttributes } from '@/lib/filterAttributes';
import { decodeFiltersFromURL, encodeFiltersToURL, formatDateRange, formatNumberRange, getDefaultValue, validateFilter } from '@/lib/filters';
import { cn } from '@/lib/utils';
import { ActiveFilter, DateRangeValue, FilterTemplate, filterTemplates, FilterValue, MultiSelectValue, NumberRangeValue, NumberValue, RadioValue, TextValue } from '@/types/filters';

// Get local timezone
const getLocalTimezone = () => Intl.DateTimeFormat().resolvedOptions().timeZone;

export default function UsagePage() {
    const router = useRouter();
    const pathname = usePathname();
    const searchParams = useSearchParams();
    const { organizationPricing } = useUserConfig();
    const auth = useAuth();
    const timezoneSelectId = useId();

    // Usage history state
    const [usageHistory, setUsageHistory] = useState<UsageHistoryResponse | null>(null);
    const [isLoadingHistory, setIsLoadingHistory] = useState(false);
    const [currentPage, setCurrentPage] = useState(() => {
        const pageParam = searchParams.get('page');
        return pageParam ? parseInt(pageParam, 10) : 1;
    });
    const [isExecutingFilters, setIsExecutingFilters] = useState(false);

    // Daily usage breakdown state (only for paid orgs)
    const [dailyUsage, setDailyUsage] = useState<DailyUsageBreakdownResponse | null>(null);
    const [isLoadingDaily, setIsLoadingDaily] = useState(false);

    // Initialize filters from URL. `activeFilters` tracks the in-progress
    // edits in the FilterBuilder; `appliedFilters` is what's actually been
    // committed via Apply (and what drives fetching + the download button).
    const [activeFilters, setActiveFilters] = useState<ActiveFilter[]>(() => {
        return decodeFiltersFromURL(searchParams, usageFilterAttributes);
    });
    const [appliedFilters, setAppliedFilters] = useState<ActiveFilter[]>(() => {
        return decodeFiltersFromURL(searchParams, usageFilterAttributes);
    });

    // Media preview dialog
    const mediaPreview = MediaPreviewDialog();

    const [isDownloadingReport, setIsDownloadingReport] = useState(false);

    // Client-side search and inline filter selection state
    const [searchQuery, setSearchQuery] = useState("");
    const [popoverOpen, setPopoverOpen] = useState(false);
    const [editingAttributeId, setEditingAttributeId] = useState<string | null>(null);
    const [selectedTimezone, setSelectedTimezone] = useState<ITimezoneOption | string>(getLocalTimezone());
    const [savingTimezone, setSavingTimezone] = useState(false);
    const [preferencesLoading, setPreferencesLoading] = useState(false);

    const addFilter = useCallback((attributeId: string) => {
        const attribute = usageFilterAttributes.find(attr => attr.id === attributeId);
        if (!attribute) return;

        const defaultValue = getDefaultValue(attribute.type);
        const newFilter: ActiveFilter = {
            attribute,
            value: defaultValue,
            isValid: validateFilter({ attribute, value: defaultValue, isValid: false }) === null,
        };

        setActiveFilters(prev => [...prev, newFilter]);
    }, []);

    const updateFilter = useCallback((index: number, value: FilterValue) => {
        setActiveFilters(prev => {
            const newFilters = [...prev];
            newFilters[index].value = value;
            newFilters[index].isValid = validateFilter(newFilters[index]) === null;
            return newFilters;
        });
    }, []);

    const applyTemplate = useCallback((template: FilterTemplate) => {
        const newFilters: ActiveFilter[] = template.filters.map(filterConfig => {
            const attribute = usageFilterAttributes.find(attr => attr.id === filterConfig.attributeId);
            if (!attribute) {
                console.warn(`Attribute ${filterConfig.attributeId} not found`);
                return null;
            }

            const filter: ActiveFilter = {
                attribute,
                value: filterConfig.value,
                isValid: false,
            };
            filter.isValid = validateFilter(filter) === null;
            return filter;
        }).filter((f): f is ActiveFilter => f !== null);

        setActiveFilters(newFilters);
    }, []);

    const getFilterIcon = (type: ActiveFilter["attribute"]["type"]) => {
        switch (type) {
            case "dateRange":
                return <Calendar className="h-4 w-4" />;
            case "multiSelect":
                return <CheckSquare className="h-4 w-4" />;
            case "number":
            case "numberRange":
                return <Hash className="h-4 w-4" />;
            case "radio":
                return <Radio className="h-4 w-4" />;
            case "tags":
                return <Tag className="h-4 w-4" />;
            case "text":
                return <Hash className="h-4 w-4" />;
            default:
                return <Filter className="h-4 w-4" />;
        }
    };

    const getFilterSummary = (filter: ActiveFilter): string => {
        switch (filter.attribute.type) {
            case "dateRange":
                return formatDateRange(filter.value as DateRangeValue);
            case "multiSelect": {
                const value = filter.value as MultiSelectValue;
                if (!value.codes || value.codes.length === 0) return "Any";
                if (value.codes.length <= 2) return value.codes.join(", ");
                return `${value.codes.slice(0, 2).join(", ")} +${value.codes.length - 2}`;
            }
            case "number": {
                const value = filter.value as NumberValue;
                return value.value !== null ? value.value.toString() : "Any";
            }
            case "numberRange":
                return formatNumberRange(filter.value as NumberRangeValue, filter.attribute.config.unit);
            case "radio": {
                const value = filter.value as RadioValue;
                const option = filter.attribute.config.radioOptions?.find(opt => opt.value === value.status);
                return option?.label || value.status;
            }
            case "tags": {
                const value = filter.value as MultiSelectValue;
                if (!value.codes || value.codes.length === 0) return "Any";
                if (value.codes.length <= 2) return value.codes.join(", ");
                return `${value.codes.slice(0, 2).join(", ")} +${value.codes.length - 2}`;
            }
            case "text": {
                const value = filter.value as TextValue;
                return value.value || "Any";
            }
            default:
                return "Any";
        }
    };

    const renderFilterInput = (filter: ActiveFilter, index: number) => {
        const error = filter.isValid ? undefined : validateFilter(filter) || undefined;

        switch (filter.attribute.type) {
            case "dateRange":
                return (
                    <DateRangeFilter
                        value={filter.value as DateRangeValue}
                        onChange={(value) => updateFilter(index, value)}
                        error={error}
                        presets={filter.attribute.config.datePresets}
                    />
                );
            case "multiSelect":
                return (
                    <MultiSelectFilter
                        options={filter.attribute.config.options || []}
                        value={filter.value as MultiSelectValue}
                        onChange={(value) => updateFilter(index, value)}
                        error={error}
                        showSelectAll={filter.attribute.config.showSelectAll}
                        searchable={filter.attribute.config.searchable}
                    />
                );
            case "number":
                return (
                    <NumberFilter
                        value={filter.value as NumberValue}
                        onChange={(value) => updateFilter(index, value)}
                        error={error}
                        placeholder={filter.attribute.config.placeholder}
                        min={filter.attribute.config.min}
                        max={filter.attribute.config.max}
                        step={filter.attribute.config.step}
                    />
                );
            case "numberRange":
                return (
                    <NumberRangeFilter
                        value={filter.value as NumberRangeValue}
                        onChange={(value) => updateFilter(index, value)}
                        error={error}
                        unit={filter.attribute.config.unit}
                        min={filter.attribute.config.min}
                        max={filter.attribute.config.max}
                        step={filter.attribute.config.step}
                        presets={filter.attribute.config.numberPresets}
                    />
                );
            case "radio":
                return (
                    <RadioFilter
                        value={filter.value as RadioValue}
                        onChange={(value) => updateFilter(index, value)}
                        error={error}
                        options={filter.attribute.config.radioOptions || []}
                    />
                );
            case "tags":
                return (
                    <TagInputFilter
                        value={filter.value as MultiSelectValue}
                        onChange={(value) => updateFilter(index, value)}
                        error={error}
                    />
                );
            case "text":
                return (
                    <TextFilter
                        value={filter.value as TextValue}
                        onChange={(value) => updateFilter(index, value)}
                        error={error}
                        placeholder={filter.attribute.config.placeholder}
                        maxLength={filter.attribute.config.maxLength}
                    />
                );
        }
    };

    // Translate the FilterBuilder state into the query-param shape the backend expects.
    const buildUsageQueryParams = (filters?: ActiveFilter[]) => {
        let filterParam: string | undefined;
        let startDate = '';
        let endDate = '';

        if (filters && filters.length > 0) {
            const dateRangeFilter = filters.find(f => f.attribute.id === 'dateRange');
            if (dateRangeFilter && dateRangeFilter.value) {
                const dateValue = dateRangeFilter.value as DateRangeValue;
                if (dateValue.from) startDate = dateValue.from.toISOString();
                if (dateValue.to) endDate = dateValue.to.toISOString();
            }

            const otherFilters = filters.filter(f => f.attribute.id !== 'dateRange');
            if (otherFilters.length > 0) {
                const filterData = otherFilters.map(filter => ({
                    attribute: filter.attribute.id,
                    type: filter.attribute.type,
                    value: filter.value,
                }));
                filterParam = JSON.stringify(filterData);
            }
        }

        return {
            ...(startDate && { start_date: startDate }),
            ...(endDate && { end_date: endDate }),
            ...(filterParam && { filters: filterParam }),
        };
    };

    // Download a CSV of all runs matching the current filters.
    const handleDownloadReport = async () => {
        if (!auth.isAuthenticated) return;
        setIsDownloadingReport(true);
        try {
            const response = await downloadUsageRunsReportApiV1OrganizationsUsageRunsReportGet({
                query: buildUsageQueryParams(appliedFilters),
            });

            if (response.data) {
                const blob = response.data as unknown as Blob;
                const url = window.URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = 'usage_runs_report.csv';
                document.body.appendChild(a);
                a.click();
                a.remove();
                window.URL.revokeObjectURL(url);
            } else {
                toast.error('Failed to download report');
            }
        } catch (error) {
            console.error('Failed to download usage report:', error);
            toast.error('Failed to download report');
        } finally {
            setIsDownloadingReport(false);
        }
    };

    // Fetch usage history
    const fetchUsageHistory = useCallback(async (page: number, filters?: ActiveFilter[], options?: { silent?: boolean }) => {
        if (!auth.isAuthenticated) return;
        if (!options?.silent) setIsLoadingHistory(true);
        try {
            const response = await getUsageHistoryApiV1OrganizationsUsageRunsGet({
                query: {
                    page,
                    limit: 8,
                    ...buildUsageQueryParams(filters),
                },
            });

            if (response.data) {
                setUsageHistory(response.data);
            }
        } catch (error) {
            console.error('Failed to fetch usage history:', error);
        } finally {
            setIsLoadingHistory(false);
        }
    }, [auth.isAuthenticated]);

    // Fetch daily usage breakdown
    const fetchDailyUsage = useCallback(async () => {
        if (!auth.isAuthenticated || !organizationPricing?.price_per_second_usd) return;

        setIsLoadingDaily(true);
        try {
            const response = await getDailyUsageBreakdownApiV1OrganizationsUsageDailyBreakdownGet({
                query: { days: 7 },
            });

            if (response.data) {
                setDailyUsage(response.data);
            }
        } catch (error) {
            console.error('Failed to fetch daily usage:', error);
        } finally {
            setIsLoadingDaily(false);
        }
    }, [auth.isAuthenticated, organizationPricing]);

    // Initial load - fetch when auth becomes available
    useEffect(() => {
        if (auth.isAuthenticated) {
            fetchUsageHistory(currentPage, appliedFilters);
        }
    }, [auth.isAuthenticated, currentPage, appliedFilters, fetchUsageHistory]);

    // Poll for new runs every 10s
    useEffect(() => {
        if (!auth.isAuthenticated) return;
        const interval = setInterval(() => {
            fetchUsageHistory(currentPage, appliedFilters, { silent: true });
        }, 10_000);
        return () => clearInterval(interval);
    }, [auth.isAuthenticated, currentPage, appliedFilters, fetchUsageHistory]);

    // Fetch daily usage when organizationPricing becomes available
    useEffect(() => {
        if (auth.isAuthenticated && organizationPricing?.price_per_second_usd) {
            fetchDailyUsage();
        }
    }, [auth.isAuthenticated, organizationPricing, fetchDailyUsage]);

    // Update URL with query parameters
    const updateUrlParams = useCallback((params: { page?: number; filters?: ActiveFilter[] }) => {
        const newParams = new URLSearchParams();

        if (params.page !== undefined) {
            newParams.set('page', params.page.toString());
        }

        if (params.filters && params.filters.length > 0) {
            const filterString = encodeFiltersToURL(params.filters);
            if (filterString) {
                const filterParams = new URLSearchParams(filterString);
                filterParams.forEach((value, key) => newParams.set(key, value));
            }
        }

        router.push(`${pathname}?${newParams.toString()}`);
    }, [pathname, router]);

    const handleApplyFilters = useCallback(async () => {
        setIsExecutingFilters(true);
        setCurrentPage(1);
        setAppliedFilters(activeFilters);
        setPopoverOpen(false);
        updateUrlParams({ page: 1, filters: activeFilters });
        await fetchUsageHistory(1, activeFilters);
        setIsExecutingFilters(false);
    }, [activeFilters, fetchUsageHistory, updateUrlParams]);

    const handleClearFilters = useCallback(async () => {
        setIsExecutingFilters(true);
        setCurrentPage(1);
        setActiveFilters([]);
        setAppliedFilters([]);
        setPopoverOpen(false);
        setEditingAttributeId(null);
        updateUrlParams({ page: 1, filters: [] });
        await fetchUsageHistory(1, []);
        setIsExecutingFilters(false);
    }, [fetchUsageHistory, updateUrlParams]);

    const handlePopoverOpenChange = useCallback((open: boolean) => {
        setPopoverOpen(open);
        if (open) {
            setActiveFilters(appliedFilters);
            setEditingAttributeId(null);
        } else {
            setEditingAttributeId(null);
        }
    }, [appliedFilters]);

    const handleRemoveFilterAndApply = useCallback(async (attributeId: string) => {
        const nextFilters = activeFilters.filter(f => f.attribute.id !== attributeId);
        setActiveFilters(nextFilters);
        setAppliedFilters(nextFilters);
        updateUrlParams({ page: 1, filters: nextFilters });
        await fetchUsageHistory(1, nextFilters);
    }, [activeFilters, fetchUsageHistory, updateUrlParams]);

    // Handle page change
    const handlePageChange = (newPage: number) => {
        setCurrentPage(newPage);
        updateUrlParams({ page: newPage, filters: appliedFilters });
        fetchUsageHistory(newPage, appliedFilters);
    };

    // Handle row click to navigate to workflow run
    const handleRowClick = (run: WorkflowRunUsageResponse) => {
        router.push(`${pathname}/runs/${run.id}`);
    };

    const handleTimezoneChange = (tz: ITimezoneOption | string) => {
        setSelectedTimezone(tz);
    };

    // Format datetime for display with timezone support
    const formatDateTime = (dateString: string) => {
        const date = new Date(dateString);
        const effectiveTz = getLocalTimezone();
        return date.toLocaleString('en-US', {
            timeZone: effectiveTz,
            year: 'numeric',
            month: 'short',
            day: 'numeric',
            hour: '2-digit',
            minute: '2-digit',
            hour12: true
        });
    };

    // Format duration for display
    const formatDuration = (seconds: number) => {
        const minutes = Math.floor(seconds / 60);
        const remainingSeconds = seconds % 60;
        if (minutes === 0) return `${remainingSeconds}s`;
        if (remainingSeconds === 0) return `${minutes}m`;
        return `${minutes}m ${remainingSeconds}s`;
    };

    const renderDispositionBadge = (disposition: string) => {
        const disp = disposition.toLowerCase();
        let glassColors = "bg-slate-500/10 text-slate-700 border-slate-500/20 dark:bg-slate-500/20 dark:text-slate-300 dark:border-slate-500/30";

        if (disp.includes("qualified")) {
            glassColors = "bg-emerald-500/10 text-emerald-700 border-emerald-500/20 dark:bg-emerald-500/20 dark:text-emerald-300 dark:border-emerald-500/30";
        } else if (disp.includes("hangup")) {
            glassColors = "bg-rose-500/10 text-rose-700 border-rose-500/20 dark:bg-rose-500/20 dark:text-rose-300 dark:border-rose-500/30";
        } else if (disp.includes("no_answer") || disp.includes("busy")) {
            glassColors = "bg-amber-500/10 text-amber-700 border-amber-500/20 dark:bg-amber-500/20 dark:text-amber-300 dark:border-amber-500/30";
        } else if (disp.includes("error") || disp.includes("fail")) {
            glassColors = "bg-red-500/10 text-red-700 border-red-500/20 dark:bg-red-500/20 dark:text-red-300 dark:border-red-500/30";
        }

        return (
            <span className={cn(
                "inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-semibold border backdrop-blur-xs shadow-xs transition-colors",
                glassColors
            )}>
                {disposition}
            </span>
        );
    };

    const filteredRuns = (usageHistory?.runs || []).filter((run) => {
        if (!searchQuery) return true;
        const q = searchQuery.toLowerCase().trim();
        return (
            (run.workflow_name || '').toLowerCase().includes(q) ||
            run.id.toString().includes(q) ||
            (run.caller_number || '').toLowerCase().includes(q) ||
            (run.called_number || '').toLowerCase().includes(q) ||
            (run.disposition || '').toLowerCase().includes(q)
        );
    });

    return (
        <div className="px-4 lg:px-6 pt-2 pb-6 space-y-4">
            <PageHeader
                title="Voice Conversations"
                subtitle="Every agent run across your organization with usage details."
                actions={
                    <div className="flex flex-wrap items-center gap-2 sm:gap-3">
                        {/* Search box */}
                        <div className="relative w-40 sm:w-56">
                            <Search className="absolute left-3 top-1/2 transform -translate-y-1/2 h-4 w-4 text-muted-foreground" />
                            <Input
                                placeholder="Search agent runs..."
                                value={searchQuery}
                                onChange={(e) => setSearchQuery(e.target.value)}
                                className="pl-10 h-9 text-xs w-full"
                            />
                        </div>

                        {/* Templates dropdown */}
                        <DropdownMenu>
                            <DropdownMenuTrigger asChild>
                                <Button variant="outline" size="sm" className="h-9 text-xs font-medium">
                                    Templates
                                </Button>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent align="end" className="w-[250px]">
                                <DropdownMenuLabel className="text-xs">Filter Templates</DropdownMenuLabel>
                                <DropdownMenuSeparator />
                                {filterTemplates.map((template) => (
                                    <DropdownMenuItem
                                        key={template.id}
                                        onClick={() => applyTemplate(template)}
                                        className="text-xs cursor-pointer"
                                    >
                                        <div className="flex flex-col">
                                            <span className="font-medium">{template.name}</span>
                                            <span className="text-xs text-muted-foreground">
                                                {template.description}
                                            </span>
                                        </div>
                                    </DropdownMenuItem>
                                ))}
                            </DropdownMenuContent>
                        </DropdownMenu>

                        {/* Download button */}
                        <Button
                            variant="outline"
                            size="sm"
                            className="h-9 text-xs font-medium"
                            onClick={handleDownloadReport}
                            disabled={isDownloadingReport}
                        >
                            <Download className="h-4 w-4 mr-2" />
                            {isDownloadingReport ? 'Preparing...' : 'Download'}
                        </Button>

                        {/* Single Multi-Stage Popover Filter */}
                        <Popover open={popoverOpen} onOpenChange={handlePopoverOpenChange}>
                            <PopoverTrigger asChild>
                                <Button
                                    variant="outline"
                                    size="sm"
                                    className="h-9 text-xs flex items-center gap-1.5"
                                >
                                    <Filter className="h-4 w-4" />
                                    <span>Select attribute to filter by</span>
                                    {appliedFilters.length > 0 && (
                                        <Badge variant="secondary" className="ml-1.5 h-5 px-1.5 text-[10px] font-semibold bg-primary/10 text-primary border-none">
                                            {appliedFilters.length}
                                        </Badge>
                                    )}
                                </Button>
                            </PopoverTrigger>
                            <PopoverContent className="w-80 p-4" align="start">
                                {editingAttributeId === null ? (
                                    /* Main View: List of available attributes */
                                    <div className="space-y-3">
                                        <div className="flex items-center justify-between border-b pb-2 mb-1">
                                            <span className="text-xs font-semibold text-foreground flex items-center gap-1.5">
                                                <Filter className="h-3.5 w-3.5" />
                                                Filter Attributes
                                            </span>
                                        </div>
                                        <div className="space-y-1">
                                            {usageFilterAttributes.map((attr) => {
                                                const activeFilter = activeFilters.find(f => f.attribute.id === attr.id);
                                                return (
                                                    <div key={attr.id} className="flex items-center justify-between group hover:bg-muted/50 rounded-md px-2 py-1.5 transition-colors">
                                                        <button
                                                            onClick={() => {
                                                                if (!activeFilter) {
                                                                    addFilter(attr.id);
                                                                }
                                                                setEditingAttributeId(attr.id);
                                                            }}
                                                            className="flex items-center justify-between flex-1 text-left text-xs"
                                                        >
                                                            <div className="flex items-center gap-2">
                                                                <span className="text-muted-foreground group-hover:text-foreground">
                                                                    {getFilterIcon(attr.type)}
                                                                </span>
                                                                <span className="font-medium text-foreground">{attr.label}</span>
                                                            </div>
                                                            {activeFilter && (
                                                                <span className="text-[11px] text-muted-foreground max-w-[120px] truncate mr-2 font-semibold">
                                                                    {getFilterSummary(activeFilter)}
                                                                </span>
                                                            )}
                                                        </button>
                                                        {activeFilter && (
                                                            <Button
                                                                variant="ghost"
                                                                size="icon"
                                                                className="h-6 w-6 text-muted-foreground hover:text-red-500"
                                                                onClick={(e) => {
                                                                    e.stopPropagation();
                                                                    handleRemoveFilterAndApply(attr.id);
                                                                }}
                                                            >
                                                                <X className="h-3.5 w-3.5" />
                                                            </Button>
                                                        )}
                                                    </div>
                                                );
                                            })}
                                        </div>
                                        {activeFilters.length > 0 && (
                                            <div className="border-t pt-2 mt-2 flex justify-between gap-2">
                                                <Button
                                                    variant="ghost"
                                                    size="sm"
                                                    className="h-8 text-xs flex-1 text-muted-foreground hover:text-foreground"
                                                    onClick={handleClearFilters}
                                                >
                                                    Clear All
                                                </Button>
                                            </div>
                                        )}
                                    </div>
                                ) : (
                                    /* Edit View: Filter input rendering */
                                    (() => {
                                        const attr = usageFilterAttributes.find(a => a.id === editingAttributeId);
                                        const filterIndex = activeFilters.findIndex(f => f.attribute.id === editingAttributeId);
                                        if (!attr || filterIndex === -1) return null;
                                        const filter = activeFilters[filterIndex];
                                        return (
                                            <div className="space-y-4">
                                                <div className="flex items-center justify-between border-b pb-2 mb-2">
                                                    <Button
                                                        variant="ghost"
                                                        size="icon"
                                                        className="h-6 w-6"
                                                        onClick={() => setEditingAttributeId(null)}
                                                    >
                                                        <ArrowLeft className="h-4 w-4" />
                                                    </Button>
                                                    <span className="text-xs font-semibold text-foreground flex items-center gap-1.5">
                                                        {getFilterIcon(attr.type)}
                                                        {attr.label}
                                                    </span>
                                                    <Button
                                                        variant="ghost"
                                                        size="icon"
                                                        className="h-6 w-6 text-muted-foreground hover:text-red-500"
                                                        onClick={() => {
                                                            handleRemoveFilterAndApply(attr.id);
                                                            setEditingAttributeId(null);
                                                        }}
                                                    >
                                                        <X className="h-4 w-4" />
                                                    </Button>
                                                </div>
                                                <div className="space-y-3">
                                                    {renderFilterInput(filter, filterIndex)}
                                                </div>
                                                <div className="flex justify-between gap-2 pt-2 border-t mt-2">
                                                    <Button
                                                        variant="outline"
                                                        size="sm"
                                                        className="h-8 text-xs flex-1"
                                                        onClick={() => setEditingAttributeId(null)}
                                                    >
                                                        Back
                                                    </Button>
                                                    <Button
                                                        size="sm"
                                                        className="h-8 text-xs flex-1"
                                                        onClick={handleApplyFilters}
                                                        disabled={!filter.isValid || isExecutingFilters}
                                                    >
                                                        Apply
                                                    </Button>
                                                </div>
                                            </div>
                                        );
                                    })()
                                )}
                            </PopoverContent>
                        </Popover>

                    </div>
                }
            />

            {/* Daily Usage Table - Only for paid organizations */}
            {organizationPricing?.price_per_second_usd && (
                <div className="mb-6">
                    <DailyUsageTable
                        data={dailyUsage}
                        isLoading={isLoadingDaily}
                    />
                </div>
            )}

            {/* Usage History */}
            <Card className="border border-border rounded-xl">
                <CardContent className="p-0">

                    {isLoadingHistory ? (
                        <div className="animate-pulse space-y-3 p-6">
                            {[...Array(5)].map((_, i) => (
                                <div key={i} className="h-12 bg-muted rounded"></div>
                            ))}
                        </div>
                    ) : usageHistory && filteredRuns.length > 0 ? (
                        <>
                            <div className="w-full overflow-hidden">
                                <table className="w-full caption-bottom text-sm border-collapse">
                                    <thead className="border-b border-border">
                                        <tr>
                                            <th className="h-12 px-4 text-left align-middle font-medium text-muted-foreground font-semibold">Run ID</th>
                                            <th className="h-12 px-4 text-left align-middle font-medium text-muted-foreground font-semibold">Agent Name</th>
                                            <th className="h-12 px-4 text-left align-middle font-medium text-muted-foreground font-semibold">Call Type</th>
                                            <th className="h-12 px-4 text-left align-middle font-medium text-muted-foreground font-semibold">Phone Number</th>
                                            <th className="h-12 px-4 text-left align-middle font-middle font-medium text-muted-foreground font-semibold">Disposition</th>
                                            <th className="h-12 px-4 text-left align-middle font-medium text-muted-foreground font-semibold">Date</th>
                                            <th className="h-12 px-4 text-right align-middle font-medium text-muted-foreground font-semibold">Duration</th>
                                            {organizationPricing?.price_per_second_usd && (
                                                <th className="h-12 px-4 text-right align-middle font-medium text-muted-foreground font-semibold">Cost (USD)</th>
                                            )}
                                            <th className="h-12 px-4 text-left align-middle font-medium text-muted-foreground font-semibold">Actions</th>
                                        </tr>
                                    </thead>
                                    <tbody className="[&_tr:last-child]:border-0">
                                        {filteredRuns.map((run) => (
                                            <tr
                                                key={run.id}
                                                className="border-b border-border transition-colors hover:bg-muted/50 cursor-pointer"
                                                onClick={() => handleRowClick(run)}
                                            >
                                                <td
                                                    className="p-4 align-middle font-mono text-sm cursor-pointer hover:underline"
                                                    onClick={() => handleRowClick(run)}
                                                >
                                                    #{run.id}
                                                </td>
                                                <td className="p-4 align-middle">{run.workflow_name || 'Unknown'}</td>
                                                <td className="p-4 align-middle">
                                                    <CallTypeCell mode={run.mode} callType={run.call_type} />
                                                </td>
                                                <td className="p-4 align-middle text-sm">
                                                    {(run.call_type === 'inbound'
                                                        ? run.caller_number
                                                        : run.called_number) || '-'}
                                                </td>
                                                <td className="p-4 align-middle">
                                                    {run.disposition ? (
                                                        renderDispositionBadge(run.disposition)
                                                    ) : (
                                                        <span className="text-sm text-muted-foreground">-</span>
                                                    )}
                                                </td>
                                                <td className="p-4 align-middle">{formatDateTime(run.created_at)}</td>
                                                <td className="p-4 align-middle text-right">
                                                    {formatDuration(run.call_duration_seconds)}
                                                </td>
                                                {organizationPricing?.price_per_second_usd && (
                                                    <td className="p-4 align-middle text-right font-medium">
                                                        {run.charge_usd !== undefined && run.charge_usd !== null
                                                            ? `$${run.charge_usd.toFixed(2)}`
                                                            : '-'
                                                        }
                                                    </td>
                                                )}
                                                <td className="p-4 align-middle">
                                                    <div className="flex space-x-2" onClick={(e) => e.stopPropagation()}>
                                                        <MediaPreviewButton
                                                            recordingUrl={run.recording_url}
                                                            fallbackRecordingUrl={run.user_recording_url ?? run.bot_recording_url}
                                                            transcriptUrl={run.transcript_url}
                                                            runId={run.id}
                                                            onOpenPreview={mediaPreview.openPreview}
                                                        />
                                                        <Button
                                                            variant="outline"
                                                            size="icon"
                                                            onClick={() => router.push(`/workflow/${run.workflow_id}/run/${run.id}`)}
                                                        >
                                                            <ExternalLink className="h-4 w-4" />
                                                        </Button>
                                                    </div>
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>

                            {usageHistory.total_pages > 1 && (
                                <div className="flex items-center justify-between p-4 px-6 border-t border-border bg-muted/10">
                                    <p className="text-sm text-muted-foreground">
                                        Page {usageHistory.page} of {usageHistory.total_pages} ({usageHistory.total_count} total runs)
                                    </p>
                                    <Pagination className="mx-0 w-auto justify-end">
                                        <PaginationContent>
                                            <PaginationItem>
                                                <PaginationPrevious
                                                    onClick={() => handlePageChange(currentPage - 1)}
                                                    className={currentPage <= 1 ? 'pointer-events-none opacity-50' : ''}
                                                />
                                            </PaginationItem>
                                            {(() => {
                                                const pages: (number | 'ellipsis')[] = [];
                                                const total = usageHistory.total_pages;
                                                const current = currentPage;
                                                if (total <= 7) {
                                                    for (let i = 1; i <= total; i++) pages.push(i);
                                                } else {
                                                    pages.push(1);
                                                    if (current > 3) pages.push('ellipsis');
                                                    for (let i = Math.max(2, current - 1); i <= Math.min(total - 1, current + 1); i++) {
                                                        pages.push(i);
                                                    }
                                                    if (current < total - 2) pages.push('ellipsis');
                                                    pages.push(total);
                                                }
                                                return pages.map((p, idx) =>
                                                    p === 'ellipsis' ? (
                                                        <PaginationItem key={`e-${idx}`}>
                                                            <PaginationEllipsis />
                                                        </PaginationItem>
                                                    ) : (
                                                        <PaginationItem key={p}>
                                                            <PaginationLink
                                                                isActive={p === current}
                                                                onClick={() => handlePageChange(p)}
                                                            >
                                                                {p}
                                                            </PaginationLink>
                                                        </PaginationItem>
                                                    )
                                                );
                                            })()}
                                            <PaginationItem>
                                                <PaginationNext
                                                    onClick={() => handlePageChange(currentPage + 1)}
                                                    className={currentPage >= usageHistory.total_pages ? 'pointer-events-none opacity-50' : ''}
                                                />
                                            </PaginationItem>
                                        </PaginationContent>
                                    </Pagination>
                                </div>
                            )}

                            {/* Summary */}
                            {appliedFilters.length > 0 && (
                                <div className="mx-6 mt-4 mb-6 p-3 bg-muted rounded-md">
                                    <p className="text-sm text-muted-foreground">
                                        Total for filtered period: <span className="font-semibold text-foreground">
                                            {(usageHistory.total_voice42_tokens || (usageHistory as any).total_convozent_tokens || 0).toLocaleString()} 42voice Tokens
                                        </span>
                                        {' • '}
                                        <span className="font-semibold text-foreground">
                                            {formatDuration(usageHistory.total_duration_seconds)}
                                        </span>
                                    </p>
                                </div>
                            )}
                        </>
                    ) : (
                        <p className="text-center py-12 text-muted-foreground">
                            {searchQuery ? "No runs match your search" : "No runs found"}
                        </p>
                    )}
                </CardContent>
            </Card>

            {/* Media Preview Dialog */}
            {mediaPreview.dialog}
        </div>
    );
}
