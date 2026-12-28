import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Loader2, Pencil, Plus, RefreshCw, Search, SearchCheck, Trash2 } from "lucide-react"
import { useEffect, useState } from "react"
import { Link } from "react-router-dom"
import { toast } from "sonner"
import { api } from "@/api/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import {
    Dialog,
    DialogContent,
    DialogFooter,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
    Select,
    SelectContent,
    SelectItem,
    SelectTrigger,
    SelectValue,
} from "@/components/ui/select"
import { Switch } from "@/components/switch"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/table"
import type { SourceInfo, Target } from "@/types"

function TargetDialog({
    open,
    onOpenChange,
    sources,
    groups,
    defaultSource,
    editing,
}: {
    open: boolean
    onOpenChange: (open: boolean) => void
    sources: SourceInfo[]
    defaultSource: string
    groups: string[]
    editing: Target | null
}) {
    const queryClient = useQueryClient()
    const [name, setName] = useState("")
    const [source, setSource] = useState("")
    const [briefingGroup, setBriefingGroup] = useState("")
    const [symbol, setSymbol] = useState("")
    const [schedule, setSchedule] = useState<"always" | "sge" | "cn_stock" | "hk_stock" | "us_stock" | "cn_futures">("always")
    const [searchQ, setSearchQ] = useState("")
    const [debouncedQ, setDebouncedQ] = useState("")
    useEffect(() => {
        const timer = setTimeout(() => setDebouncedQ(searchQ.trim()), 400)
        return () => clearTimeout(timer)
    }, [searchQ])
    const [extraValues, setExtraValues] = useState<Record<string, string>>({})
    const [verifyResult, setVerifyResult] = useState<
        | {
              ok: true
              quote: {
                  name: string
                  last: number
                  prev_close: number | null
                  reference_label?: string
                  unit: string
                  time: string
                  extra?: Record<string, unknown>
              }
          }
        | { ok: false; error: string }
        | null
    >(null)

    // 打开时回填
    useEffect(() => {
        if (open) {
            const initialSource = editing?.source ?? (defaultSource || sources[0]?.name || "")
            setName(editing?.name ?? "")
            setSource(initialSource)
            setBriefingGroup(editing?.briefing_group ?? "")
            setSymbol(editing?.symbol ?? "")
            setSchedule(editing?.schedule ?? "always")
            const values: Record<string, string> = {}
            for (const f of sources.find((s) => s.name === initialSource)?.extra_fields ?? []) {
                values[f.key] = String(editing?.extra?.[f.key] ?? f.default ?? "")
            }
            setExtraValues(values)
        }
    }, [open, editing, defaultSource, sources])

    const sourceMeta = sources.find((s) => s.name === source)

    const { data: searchResults, isFetching: searching } = useQuery({
        queryKey: ["stockSearch", debouncedQ],
        queryFn: () => api.searchTargets(debouncedQ, source),
        enabled: !!sourceMeta?.searchable && debouncedQ.length >= 1,
        staleTime: 60_000,
        retry: false,
    })

    function buildExtra(): Record<string, unknown> {
        const extra: Record<string, unknown> = {}
        for (const f of sourceMeta?.extra_fields ?? []) {
            const value = (extraValues[f.key] ?? String(f.default ?? "")).trim()
            if (value) extra[f.key] = f.type === "number" ? Math.trunc(Number(value)) : value
        }
        return extra
    }

    const verifyMutation = useMutation({
        mutationFn: async () =>
            api.verifySymbol({ source, symbol: symbol.trim(), extra: buildExtra() }),
        onSuccess: (r) => setVerifyResult({ ok: true, quote: r.quote }),
        onError: (err) => setVerifyResult({ ok: false, error: err.message }),
    })

    const mutation = useMutation({
        mutationFn: async () => {
            const payload: Partial<Target> = {
                name,
                source,
                symbol,
                schedule,
                briefing_group: briefingGroup.trim(),
            }
            const extra = buildExtra()
            if (sourceMeta?.extra_fields.length) {
                // 未在表单展示的高级参数保留；换源或改请求地址时不沿用旧请求头。
                const saved = editing?.source === source ? editing.extra : undefined
                if (saved && (!("url" in extra) || saved.url === extra.url)) {
                    const merged: Record<string, unknown> = { ...saved }
                    for (const f of sourceMeta.extra_fields) {
                        if (f.key in extra) merged[f.key] = extra[f.key]
                        else delete merged[f.key]
                    }
                    payload.extra = merged
                } else {
                    payload.extra = extra
                }
            }
            if (editing) return api.updateTarget(editing.id, payload)
            return api.createTarget(payload)
        },
        onSuccess: () => {
            toast.success(editing ? "标的已更新" : "标的已创建")
            queryClient.invalidateQueries({ queryKey: ["targets"] })
            queryClient.invalidateQueries({ queryKey: ["dashboard"] })
            onOpenChange(false)
        },
        onError: (err) => toast.error(`保存失败: ${err.message}`),
    })

    return (
        <Dialog open={open} onOpenChange={onOpenChange}>
            <DialogContent className="grid-cols-1 [overflow-wrap:anywhere] sm:max-w-md">
                <DialogHeader>
                    <DialogTitle>{editing ? "编辑标的" : "新增监控标的"}</DialogTitle>
                </DialogHeader>
                <div className="space-y-4">
                    <div className="space-y-1.5">
                        <Label>名称</Label>
                        <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="如: 上金所黄金9999" />
                    </div>
                    <div className="space-y-1.5">
                        <Label>数据源</Label>
                        <Select
                            value={source}
                            onValueChange={(next) => {
                                setSource(next)
                                const fields = sources.find((s) => s.name === next)?.extra_fields ?? []
                                setExtraValues(Object.fromEntries(fields.map((f) => [f.key, String(f.default ?? "")])))
                                setSymbol("")
                                setVerifyResult(null)
                            }}
                        >
                            <SelectTrigger>
                                <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                                {sources.map((s) => (
                                    <SelectItem key={s.name} value={s.name}>
                                        {s.description || s.name}
                                    </SelectItem>
                                ))}
                            </SelectContent>
                        </Select>
                    </div>
                    <div className="space-y-1.5">
                        <div className="flex items-center justify-between">
                            <Label htmlFor="target-symbol">{sourceMeta?.symbol_label ?? "代码"}</Label>
                            <button
                                type="button"
                                className="flex items-center gap-1 text-xs text-muted-foreground transition-colors hover:text-foreground disabled:opacity-50"
                                disabled={!source || !symbol.trim() || verifyMutation.isPending}
                                onClick={() => {
                                    setVerifyResult(null)
                                    verifyMutation.mutate()
                                }}
                            >
                                {verifyMutation.isPending ? (
                                    <Loader2 className="size-3.5 animate-spin" />
                                ) : (
                                    <SearchCheck className="size-3.5" />
                                )}
                                {verifyMutation.isPending ? "查询中…" : "验证"}
                            </button>
                        </div>
                        {sourceMeta?.searchable && (
                            <div className="relative">
                                <Search className="absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
                                <Input
                                    value={searchQ}
                                    onChange={(e) => setSearchQ(e.target.value)}
                                    className="pl-8"
                                    placeholder="搜名称/拼音/代码，如: 腾讯 / gzmt / 00700"
                                />
                            </div>
                        )}
                        <Input
                            id="target-symbol"
                            value={symbol}
                            onChange={(e) => {
                                setSymbol(e.target.value)
                                setVerifyResult(null)
                            }}
                            placeholder={sourceMeta?.known_symbols[Object.keys(sourceMeta?.known_symbols ?? {})[0] ?? ""]
                                ? `如: ${Object.keys(sourceMeta.known_symbols)[0]}` : "输入数据源提供的代码或链接"}
                        />
                        {verifyResult && (
                            <div
                                className={`rounded-md px-2.5 py-1.5 text-xs ${
                                    verifyResult.ok ? "bg-green-50 text-green-700" : "bg-red-50 text-red-700"
                                }`}
                            >
                                {verifyResult.ok ? (
                                    verifyResult.quote.extra?.kind === "stock" ? (
                                        <>
                                            ✓ 可用：{verifyResult.quote.name || symbol} ·{" "}
                                            {verifyResult.quote.extra.in_stock ? (
                                                <span className="font-semibold text-green-700">
                                                    有货 {String(verifyResult.quote.extra.stock_count)}/
                                                    {String(verifyResult.quote.extra.sku_total ?? "?")} 个{
                                                        String(verifyResult.quote.extra.stock_unit ?? "面额")
                                                    }
                                                </span>
                                            ) : (
                                                <span className="font-semibold">全部售罄</span>
                                            )}
                                        </>
                                    ) : (
                                        <>
                                            ✓ 可用：{verifyResult.quote.name || symbol}
                                            最新价{" "}
                                            <span className="font-semibold tabular-nums">
                                                {verifyResult.quote.last.toFixed(2)}
                                            </span>
                                            {verifyResult.quote.unit && (
                                                <span className="ml-0.5">{verifyResult.quote.unit}</span>
                                            )}
                                            {verifyResult.quote.prev_close != null && (
                                                <span className="ml-1 opacity-80">
                                                    ({verifyResult.quote.reference_label ?? "昨收"}{" "}
                                                    {verifyResult.quote.prev_close.toFixed(2)})
                                                </span>
                                            )}
                                        </>
                                    )
                                ) : (
                                    <>✗ {verifyResult.error}</>
                                )}
                            </div>
                        )}
                        {sourceMeta?.searchable && debouncedQ && (
                            <div className="max-h-44 space-y-1 overflow-y-auto rounded-md border p-1.5">
                                {searching && (
                                    <div className="flex items-center gap-1.5 px-1 py-1 text-xs text-muted-foreground">
                                        <Loader2 className="size-3 animate-spin" /> 搜索中…
                                    </div>
                                )}
                                {!searching && searchResults && searchResults.length === 0 && (
                                    <div className="px-1 py-1 text-xs text-muted-foreground">无匹配结果</div>
                                )}
                                {searchResults?.map((item) => (
                                    <button
                                        key={item.symbol}
                                        type="button"
                                        className="flex w-full items-center justify-between gap-2 rounded px-1.5 py-1 text-left text-xs hover:bg-accent"
                                        onClick={() => {
                                            setSymbol(item.symbol)
                                            if (!name) setName(item.name)
                                            setSearchQ("")
                                            setVerifyResult(null)
                                        }}
                                    >
                                        <span className="flex min-w-0 items-center gap-1.5">
                                            <span className="shrink-0 rounded bg-muted px-1 py-0.5 text-[10px] text-muted-foreground">
                                                {item.label}
                                            </span>
                                            <span className="truncate">{item.name}</span>
                                        </span>
                                        <span className="shrink-0 font-mono text-muted-foreground">{item.symbol}</span>
                                    </button>
                                ))}
                            </div>
                        )}
                        {sourceMeta && Object.keys(sourceMeta.known_symbols).length > 0 && (
                            <div className="flex flex-wrap gap-1.5 pt-1">
                                {Object.entries(sourceMeta.known_symbols).map(([code, label]) => (
                                    <button
                                        key={code}
                                        type="button"
                                        className="rounded bg-muted px-2 py-0.5 text-xs hover:bg-accent"
                                        onClick={() => setSymbol(code)}
                                        title={label}
                                    >
                                        {code}
                                    </button>
                                ))}
                            </div>
                        )}
                    </div>
                    {sourceMeta?.extra_fields.length ? (
                        <div className="space-y-3 rounded-md border p-3">
                            {sourceMeta.extra_fields.map((f) => (
                                <div key={f.key} className="space-y-1.5">
                                    <Label htmlFor={`extra-${f.key}`}>{f.label}{f.required ? "（必填）" : ""}</Label>
                                    {f.options ? (
                                        <Select
                                            value={extraValues[f.key] ?? String(f.default ?? "")}
                                            onValueChange={(v) => setExtraValues((prev) => ({ ...prev, [f.key]: v }))}
                                        >
                                            <SelectTrigger id={`extra-${f.key}`}><SelectValue /></SelectTrigger>
                                            <SelectContent>
                                                {Object.entries(f.options).map(([value, label]) => (
                                                    <SelectItem key={value} value={value}>{label}</SelectItem>
                                                ))}
                                            </SelectContent>
                                        </Select>
                                    ) : (
                                        <Input
                                            id={`extra-${f.key}`}
                                            type={f.type ?? "text"}
                                            min={f.min}
                                            value={extraValues[f.key] ?? String(f.default ?? "")}
                                            placeholder={f.placeholder}
                                            onChange={(e) => setExtraValues((prev) => ({ ...prev, [f.key]: e.target.value }))}
                                        />
                                    )}
                                </div>
                            ))}
                        </div>
                    ) : null}
                    {sourceMeta?.hint && <p className="text-xs text-muted-foreground">{sourceMeta.hint}</p>}
                    <div className="space-y-1.5">
                        <Label htmlFor="briefing-group">简报分组</Label>
                        <Input
                            id="briefing-group"
                            value={briefingGroup}
                            onChange={(e) => setBriefingGroup(e.target.value)}
                            maxLength={24}
                            list="briefing-groups"
                            placeholder={sourceMeta ? `自动 · ${sourceMeta.category}` : "跟随数据源"}
                        />
                        <datalist id="briefing-groups">
                            {groups.map((group) => (
                                <option key={group} value={group} />
                            ))}
                        </datalist>
                        <p className="text-xs text-muted-foreground">留空跟随数据源，填写相同名称的标的会合并到一组。</p>
                    </div>
                    <div className="space-y-1.5">
                        <Label>轮询时段</Label>
                        <Select
                            value={schedule}
                            onValueChange={(v) =>
                                setSchedule(v as "always" | "sge" | "cn_stock" | "hk_stock" | "us_stock" | "cn_futures")
                            }
                        >
                            <SelectTrigger>
                                <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                                <SelectItem value="always">全时段</SelectItem>
                                <SelectItem value="sge">仅上金所交易时段</SelectItem>
                                <SelectItem value="cn_stock">仅A股交易时段</SelectItem>
                                <SelectItem value="hk_stock">仅港股交易时段</SelectItem>
                                <SelectItem value="us_stock">仅美股交易时段</SelectItem>
                                <SelectItem value="cn_futures">仅国内期货交易时段</SelectItem>
                            </SelectContent>
                        </Select>
                    </div>
                </div>
                <DialogFooter className="max-sm:grid max-sm:grid-cols-2 max-sm:gap-3">
                    <Button variant="outline" onClick={() => onOpenChange(false)}>
                        取消
                    </Button>
                    <Button onClick={() => mutation.mutate()} disabled={mutation.isPending || !name || !symbol}>
                        {mutation.isPending ? "保存中…" : "保存"}
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    )
}

export function TargetsPage() {
    const queryClient = useQueryClient()
    const { data, isLoading } = useQuery({ queryKey: ["targets"], queryFn: api.listTargets, refetchInterval: 30_000 })
    const targets = data?.targets
    const { data: sourceData } = useQuery({ queryKey: ["sources"], queryFn: api.listSources })
    const sources = sourceData?.sources
    const categoryBySource = new Map(sources?.map((s) => [s.name, s.category]))
    const groups = new Set(categoryBySource.values())
    for (const target of targets ?? []) {
        if (target.briefing_group) groups.add(target.briefing_group)
    }
    const [dialogOpen, setDialogOpen] = useState(false)
    const [editing, setEditing] = useState<Target | null>(null)

    const refreshMutation = useMutation({
        mutationFn: (id: string) => api.refreshTarget(id),
        onSuccess: (r) => {
            if (r.ok) toast.success("刷新成功")
            else toast.error(`刷新失败: ${r.last_error ?? "未知错误"}`)
            queryClient.invalidateQueries({ queryKey: ["targets"] })
        },
        onError: (err) => toast.error(err.message),
    })

    const eventToggle = useMutation({
        mutationFn: api.toggleEvent,
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ["settings"] })
            return queryClient.invalidateQueries({ queryKey: ["targets"] })
        },
        onError: (err) => toast.error(err.message),
    })

    const toggleMutation = useMutation({
        mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) => api.updateTarget(id, { enabled }),
        onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ["targets"] })
            queryClient.invalidateQueries({ queryKey: ["dashboard"] })
        },
    })

    const deleteMutation = useMutation({
        mutationFn: (id: string) => api.deleteTarget(id),
        onSuccess: () => {
            toast.success("标的及关联规则已删除")
            queryClient.invalidateQueries({ queryKey: ["targets"] })
            queryClient.invalidateQueries({ queryKey: ["rules"] })
            queryClient.invalidateQueries({ queryKey: ["dashboard"] })
        },
        onError: (err) => toast.error(err.message),
    })

    return (
        <div className="space-y-4">
            <div className="flex items-center justify-between">
                <h1 className="text-xl font-semibold">监控标的</h1>
                <Button
                    size="sm"
                    onClick={() => {
                        setEditing(null)
                        setDialogOpen(true)
                    }}
                >
                    <Plus className="size-4" /> 新增标的
                </Button>
            </div>

            {data?.event_monitors?.map((monitor) => (
                <Card key={monitor.id}>
                    <CardContent className="flex flex-wrap items-center justify-between gap-3 p-4">
                        <div className="space-y-1">
                            <div className="flex flex-wrap items-center gap-2">
                                <Badge variant="outline">事件监控</Badge>
                                <span className="font-medium">{monitor.name}</span>
                                <span className={monitor.enabled === false ? "text-sm text-muted-foreground" : monitor.status === "正常" ? "text-sm text-green-600" : "text-sm text-amber-600"}>
                                    {monitor.status}
                                </span>
                            </div>
                            <div className="text-xs text-muted-foreground">
                                {monitor.source} · 每 {monitor.interval_seconds % 60 === 0
                                    ? `${monitor.interval_seconds / 60} 分钟` : `${monitor.interval_seconds} 秒`}
                                {monitor.enabled === undefined && " · 外部定时任务"}
                            </div>
                            <div className="text-xs text-muted-foreground">
                                {monitor.last_check ? `最近检查 ${new Date(monitor.last_check * 1000).toLocaleString("zh-CN", { hour12: false })}` : "尚未检查"}
                            </div>
                        </div>
                        <div className="flex w-full items-center justify-between gap-4 sm:w-auto">
                            <Link className="text-sm text-primary hover:underline" to={`/alerts?target_id=${monitor.id}`}>
                                查看告警历史
                            </Link>
                            {monitor.enabled !== undefined && (
                                <Switch
                                    aria-label={`启用${monitor.name}`}
                                    checked={monitor.enabled}
                                    disabled={eventToggle.isPending}
                                    onCheckedChange={(enabled) => eventToggle.mutate({ id: monitor.id, enabled })}
                                />
                            )}
                        </div>
                    </CardContent>
                </Card>
            ))}

            <Card>
                <CardContent className="p-0">
                    <Table className="monitor-list">
                        <TableHeader>
                            <TableRow>
                                <TableHead>名称</TableHead>
                                <TableHead>数据源</TableHead>
                                <TableHead>代码</TableHead>
                                <TableHead className="text-right">最新价</TableHead>
                                <TableHead>状态</TableHead>
                                <TableHead className="text-right">启用</TableHead>
                                <TableHead className="text-right">操作</TableHead>
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {isLoading && (
                                <TableRow>
                                    <TableCell colSpan={7} className="py-10 text-center text-muted-foreground">
                                        加载中…
                                    </TableCell>
                                </TableRow>
                            )}
                            {targets?.map((t) => (
                                <TableRow key={t.id}>
                                    <TableCell className="font-medium">{t.name}</TableCell>
                                    <TableCell className="max-lg:col-span-2 max-lg:flex max-lg:flex-wrap max-lg:items-center max-lg:gap-2">
                                        <Badge variant="outline" className="hidden lg:inline-flex">{sources?.find((s) => s.name === t.source)?.description || t.source}</Badge>
                                        <Badge variant="outline" className="lg:hidden">{t.source}</Badge>
                                        <div className="text-xs text-muted-foreground lg:mt-1">
                                            {t.briefing_group || categoryBySource.get(t.source)}
                                        </div>
                                    </TableCell>
                                    <TableCell className="font-mono text-xs text-muted-foreground [overflow-wrap:anywhere] max-lg:col-span-2">{t.symbol}</TableCell>
                                    <TableCell className={`tabular-nums max-lg:col-span-2 max-lg:row-start-2 lg:text-right ${t._status?.quote?.last == null ? "max-lg:hidden" : ""}`}>
                                        {t._status?.quote?.last != null ? (
                                            t._status.quote.extra?.kind === "stock" ? (
                                                <span className="text-xs">
                                                    {t._status.quote.extra.in_stock ? (
                                                        <span className="text-green-600">
                                                            有货 {t._status.quote.last}/
                                                            {String(t._status.quote.extra.sku_total ?? "?")} 个
                                                            {String(t._status.quote.extra.stock_unit ?? "面额")}
                                                        </span>
                                                    ) : (
                                                        <span className="text-muted-foreground">售罄</span>
                                                    )}
                                                </span>
                                            ) : (
                                                <>
                                                    {t._status.quote.last.toFixed(2)}
                                                    <span className="ml-1 text-xs lg:hidden">{t._status.quote.unit}</span>
                                                    {t._status.quote.prev_close != null && (
                                                        <span className="ml-1 text-xs text-muted-foreground">
                                                            ({t._status.quote.reference_label ?? "昨收"}{" "}
                                                            {t._status.quote.prev_close.toFixed(2)})
                                                        </span>
                                                    )}
                                                </>
                                            )
                                        ) : (
                                            <span className="text-muted-foreground">—</span>
                                        )}
                                    </TableCell>
                                    <TableCell>
                                        {!t.enabled ? (
                                            <span className="text-xs text-muted-foreground">已停用</span>
                                        ) : t._status?.last_error ? (
                                            <span className="text-xs text-red-600" title={t._status.last_error}>
                                                轮询失败
                                            </span>
                                        ) : t._status?.quote ? (
                                            <span className="text-xs text-green-600">正常</span>
                                        ) : (
                                            <span className="text-xs text-muted-foreground">等待数据</span>
                                        )}
                                    </TableCell>
                                    <TableCell className="monitor-switch text-right">
                                        <Switch
                                            aria-label={`启用${t.name}`}
                                            checked={t.enabled}
                                            onCheckedChange={(v) => toggleMutation.mutate({ id: t.id, enabled: v })}
                                        />
                                    </TableCell>
                                    <TableCell className="monitor-actions text-right">
                                        <div className="flex justify-end gap-2 lg:gap-1">
                                            <Button
                                                variant="ghost"
                                                size="icon"
                                                title="立即刷新"
                                                onClick={() => refreshMutation.mutate(t.id)}
                                            >
                                                <RefreshCw className="size-4" />
                                            </Button>
                                            <Button
                                                variant="ghost"
                                                size="icon"
                                                title="编辑"
                                                onClick={() => {
                                                    setEditing(t)
                                                    setDialogOpen(true)
                                                }}
                                            >
                                                <Pencil className="size-4" />
                                            </Button>
                                            <Button
                                                variant="ghost"
                                                size="icon"
                                                title="删除"
                                                className="text-red-600 hover:text-red-700"
                                                onClick={() => {
                                                    if (confirm(`删除「${t.name}」及其关联规则？`))
                                                        deleteMutation.mutate(t.id)
                                                }}
                                            >
                                                <Trash2 className="size-4" />
                                            </Button>
                                        </div>
                                    </TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                </CardContent>
            </Card>

            <TargetDialog
                open={dialogOpen}
                onOpenChange={setDialogOpen}
                sources={sources ?? []}
                groups={[...groups]}
                defaultSource={sourceData?.default_source ?? ""}
                editing={editing}
            />
        </div>
    )
}
