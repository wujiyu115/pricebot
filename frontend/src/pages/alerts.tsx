import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { ChevronDown, History, Trash2 } from "lucide-react"
import { useState } from "react"
import { useSearchParams } from "react-router-dom"
import { toast } from "sonner"
import { api } from "@/api/client"
import { badgeVariants } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/table"
import type { Alert } from "@/types"

function fmtTime(ts: number): string {
    return new Date(ts * 1000).toLocaleString("zh-CN", { hour12: false })
}

function DeliveryStatus({ results }: Pick<Alert, "results">) {
    const total = results?.length ?? 0
    const sent = results?.filter((r) => r.ok).length ?? 0
    const failed = results?.find((r) => !r.ok)
    if (!total) return <span className={badgeVariants({ variant: "outline" })}>无渠道结果</span>
    const color = sent === total ? "bg-green-100 text-green-800"
        : sent ? "bg-amber-100 text-amber-800" : "bg-red-100 text-red-800"
    return (
        <span
            className={badgeVariants({ variant: "outline", className: `shrink-0 whitespace-nowrap border-transparent ${color}` })}
            title={failed?.detail}
        >
            {sent === total ? `已推送 ${total} 渠道` : sent ? `已推送 ${sent}/${total} 渠道` : "推送失败"}
        </span>
    )
}

function MobileAlert({ alert, target }: { alert: Alert; target: string }) {
    return (
        <details className="group text-sm [overflow-wrap:anywhere]">
            <summary className="scroll-mt-24 cursor-pointer list-none space-y-1.5 p-4 [&::-webkit-details-marker]:hidden">
                <span className="flex items-center gap-2">
                    <span className="flex-1 font-medium">{alert.rule_name}</span>
                    <DeliveryStatus results={alert.results} />
                    <ChevronDown aria-hidden className="size-4 shrink-0 text-muted-foreground group-open:rotate-180" />
                </span>
                <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                    <span>{fmtTime(alert.ts)}</span>
                    {target && <span>{target}</span>}
                    {alert.price != null && <span className="font-medium tabular-nums text-foreground">触发价 {alert.price.toFixed(2)}</span>}
                </span>
            </summary>
            <div className="space-y-2 bg-muted/40 px-4 py-3">
                <p className="whitespace-pre-wrap leading-relaxed">
                    {alert.message.split(/(https?:\/\/[^\s]+)/gi).map((part, i) => i % 2 ? (
                        <a key={i} className="text-blue-600 underline" href={part} target="_blank" rel="noreferrer">{part}</a>
                    ) : part)}
                </p>
                {alert.results?.map((r) => (
                    <p key={r.channel} className={`text-xs ${r.ok ? "text-muted-foreground" : "text-red-600"}`}>
                        {r.channel} · {r.ok ? "已推送" : `失败 ${r.detail || "未知原因"}`}
                    </p>
                ))}
            </div>
        </details>
    )
}

export function AlertsPage() {
    const queryClient = useQueryClient()
    const [limit, setLimit] = useState("100")
    const [params, setParams] = useSearchParams()
    const targetId = params.get("target_id") || "all"

    const { data } = useQuery({ queryKey: ["targets"], queryFn: api.listTargets })
    const targets = [...(data?.targets ?? []), ...(data?.event_monitors ?? [])]
    const { data: alerts, isLoading } = useQuery({
        queryKey: ["alerts", limit, targetId],
        queryFn: () => api.listAlerts(Number(limit), targetId === "all" ? undefined : targetId),
        refetchInterval: 30_000,
    })

    const clearMutation = useMutation({
        mutationFn: api.clearAlerts,
        onSuccess: () => {
            toast.success("告警日志已清空")
            queryClient.invalidateQueries({ queryKey: ["alerts"] })
            queryClient.invalidateQueries({ queryKey: ["dashboard"] })
        },
        onError: (err) => toast.error(err.message),
    })

    const nameById = new Map(targets.map((t) => [t.id, t.name]))

    return (
        <div className="space-y-4">
            <div className="grid grid-cols-[1fr_auto] items-center gap-3 md:grid-cols-[1fr_auto_auto] md:items-end">
                <h1 className="flex items-center gap-2 self-center text-xl font-semibold">
                    <History className="size-5" />
                    告警历史
                </h1>
                <div className="col-span-2 row-start-2 flex items-end gap-3 md:col-span-1 md:row-auto">
                    <div className="min-w-0 flex-1 space-y-1">
                        <span className="text-xs text-muted-foreground">标的筛选</span>
                        <Select value={targetId} onValueChange={(id) => setParams(id === "all" ? {} : { target_id: id })}>
                            <SelectTrigger aria-label="标的筛选" className="md:w-52 [&>span]:truncate [&>svg]:shrink-0">
                                <SelectValue />
                            </SelectTrigger>
                            <SelectContent className="max-w-[calc(100vw-2rem)] [overflow-wrap:anywhere]">
                                <SelectItem value="all">全部标的</SelectItem>
                                {targets.map((t) => (
                                    <SelectItem key={t.id} value={t.id}>
                                        {t.name}
                                    </SelectItem>
                                ))}
                            </SelectContent>
                        </Select>
                    </div>
                    <div className="space-y-1">
                        <span className="text-xs text-muted-foreground">条数</span>
                        <Select value={limit} onValueChange={setLimit}>
                            <SelectTrigger aria-label="条数" className="w-24">
                                <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                                {["50", "100", "200", "500"].map((n) => (
                                    <SelectItem key={n} value={n}>
                                        {n}
                                    </SelectItem>
                                ))}
                            </SelectContent>
                        </Select>
                    </div>
                </div>
                <Button
                    variant="outline"
                    size="sm"
                    className="col-start-2 row-start-1 h-10 text-red-600 hover:text-red-700 md:col-auto md:row-auto"
                    disabled={!alerts?.length || clearMutation.isPending}
                    onClick={() => {
                        if (confirm("确定清空所有标的的告警记录？此操作无法撤销。")) clearMutation.mutate()
                    }}
                >
                    <Trash2 className="size-4" /> 清空
                </Button>
            </div>

            <Card>
                <CardContent className="p-0">
                    <div className="divide-y lg:hidden">
                        {isLoading && <p className="py-10 text-center text-sm text-muted-foreground">加载中…</p>}
                        {alerts?.length === 0 && <p className="py-10 text-center text-sm text-muted-foreground">暂无告警记录</p>}
                        {alerts?.map((a) => (
                            <MobileAlert key={a.id} alert={a} target={nameById.get(a.target_id) ?? a.target_id} />
                        ))}
                    </div>
                    <Table className="hidden lg:table">
                        <TableHeader>
                            <TableRow>
                                <TableHead>时间</TableHead>
                                <TableHead>规则</TableHead>
                                <TableHead>标的</TableHead>
                                <TableHead className="text-right">触发价</TableHead>
                                <TableHead>推送结果</TableHead>
                            </TableRow>
                        </TableHeader>
                        <TableBody>
                            {isLoading && (
                                <TableRow>
                                    <TableCell colSpan={5} className="py-10 text-center text-muted-foreground">
                                        加载中…
                                    </TableCell>
                                </TableRow>
                            )}
                            {alerts?.length === 0 && (
                                <TableRow>
                                    <TableCell colSpan={5} className="py-10 text-center text-muted-foreground">
                                        暂无告警记录——等价格触达你的规则，或去「告警规则」页加一条
                                    </TableCell>
                                </TableRow>
                            )}
                            {alerts?.map((a) => (
                                <TableRow key={a.id} title={a.message}>
                                    <TableCell className="whitespace-nowrap text-muted-foreground">
                                        {fmtTime(a.ts)}
                                    </TableCell>
                                    <TableCell className="font-medium [overflow-wrap:anywhere]">{a.rule_name}</TableCell>
                                    <TableCell className="[overflow-wrap:anywhere]">{(nameById.get(a.target_id) ?? a.target_id) || "—"}</TableCell>
                                    <TableCell className="text-right tabular-nums">
                                        {a.price == null ? "—" : a.price.toFixed(2)}
                                    </TableCell>
                                    <TableCell><DeliveryStatus results={a.results} /></TableCell>
                                </TableRow>
                            ))}
                        </TableBody>
                    </Table>
                </CardContent>
            </Card>

            <p className="text-xs text-muted-foreground">
                推送失败常见原因：渠道未启用、Bark 设备 Key 无效、Webhook 地址不可达——见「推送渠道」页，修复后可发测试推送验证。
            </p>
        </div>
    )
}
