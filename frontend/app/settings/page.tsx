'use client'

import { useEffect, useState } from 'react'
import Link from 'next/link'
import { motion } from 'framer-motion'
import {
  User,
  Cpu,
  Key,
  Shield,
  Palette,
  Sliders,
  Check,
  Eye,
  EyeOff,
  Sparkles,
  Moon,
  Sun,
  Monitor,
  Bell,
  Globe,
  Zap,
  BrainCircuit,
  MessageSquare,
  PhoneCall,
  Layers,
  Loader2,
  AlertCircle,
  Smartphone,
  Speaker,
  AlertTriangle,
  LayoutDashboard,
  Repeat,
  Calendar,
  Clock,
  RefreshCw,
  CheckCircle2,
} from 'lucide-react'
import { AppShell } from '@/components/app-shell'
import { GlassCard } from '@/components/glass-card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Switch } from '@/components/ui/switch'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { cn } from '@/lib/utils'
import { llmModels } from '@/lib/data'
import {
  fetchDigestPreferences,
  saveDigestPreferences,
  type DigestChannel,
  type DigestPreferences,
} from '@/services/api/auth'
import {
  acknowledgeReminder,
  dismissReminder,
  fetchOverdueReminders,
  fetchReminderHistory,
  fetchReminderPreferences,
  fetchReminderSummary,
  fetchUpcomingReminders,
  resetReminderPreferences,
  snoozeReminder,
  updateReminderPreferences,
  type Reminder,
  type ReminderPreferences,
  type ReminderSummary,
} from '@/services/api/reminders'

const sections = [
  { id: 'profile', label: 'Profile', icon: User },
  { id: 'delivery', label: 'Task Delivery', icon: PhoneCall },
  { id: 'jarvis', label: 'Jarvis Reminder Agent', icon: BrainCircuit },
  { id: 'models', label: 'AI Models', icon: Cpu },
  { id: 'api-keys', label: 'API Keys', icon: Key },
  { id: 'security', label: 'Security', icon: Shield },
  { id: 'appearance', label: 'Appearance', icon: Palette },
  { id: 'preferences', label: 'Preferences', icon: Sliders },
]

export default function SettingsPage() {
  const [activeSection, setActiveSection] = useState('profile')
  const [showKeys, setShowKeys] = useState<Record<string, boolean>>({})
  const [enabledModels, setEnabledModels] = useState<Record<string, boolean>>({
    gpt4o: true,
    claude35: true,
    gemini15: true,
    claude3op: false,
    llama3405: false,
    mistralL: true,
  })
  const [defaultModel, setDefaultModel] = useState('claude35')

  // Daily task delivery (real backend preference: on/off + SMS/call channel)
  const [digest, setDigest] = useState<DigestPreferences | null>(null)
  const [digestLoading, setDigestLoading] = useState(true)
  const [digestSaving, setDigestSaving] = useState(false)
  const [digestError, setDigestError] = useState<string | null>(null)
  const [digestSaved, setDigestSaved] = useState(false)

  // Jarvis Reminder Agent (persistent backend preferences + real reminder data)
  const [prefs, setPrefs] = useState<ReminderPreferences | null>(null)
  const [draft, setDraft] = useState<ReminderPreferences | null>(null)
  const [jarvisLoading, setJarvisLoading] = useState(false)
  const [jarvisSaving, setJarvisSaving] = useState(false)
  const [jarvisError, setJarvisError] = useState<string | null>(null)
  const [jarvisSaved, setJarvisSaved] = useState(false)
  const [upcoming, setUpcoming] = useState<Reminder[]>([])
  const [overdue, setOverdue] = useState<Reminder[]>([])
  const [history, setHistory] = useState<Reminder[]>([])
  const [summary, setSummary] = useState<ReminderSummary | null>(null)
  const [resetConfirm, setResetConfirm] = useState(false)
  const [actionBusyId, setActionBusyId] = useState<number | null>(null)

  const toggleKey = (id: string) => setShowKeys((p) => ({ ...p, [id]: !p[id] }))

  const loadJarvis = async () => {
    setJarvisLoading(true)
    setJarvisError(null)
    try {
      const [nextPrefs, nextUpcoming, nextOverdue, nextHistory, nextSummary] = await Promise.all([
        fetchReminderPreferences(),
        fetchUpcomingReminders(),
        fetchOverdueReminders(),
        fetchReminderHistory(50),
        fetchReminderSummary(),
      ])
      setPrefs(nextPrefs)
      setDraft(nextPrefs)
      setUpcoming(nextUpcoming)
      setOverdue(nextOverdue)
      setHistory(nextHistory)
      setSummary(nextSummary)
    } catch (err) {
      setJarvisError(err instanceof Error ? err.message : 'Failed to load reminder settings')
    } finally {
      setJarvisLoading(false)
    }
  }

  useEffect(() => {
    if (activeSection === 'jarvis' && !prefs && !jarvisLoading) {
      loadJarvis()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeSection])

  const setDraftField = <K extends keyof ReminderPreferences,>(key: K, value: ReminderPreferences[K]) => {
    setDraft((prev) => (prev ? { ...prev, [key]: value } : prev))
    setJarvisSaved(false)
  }

  const saveJarvis = async () => {
    if (!draft || jarvisSaving) return
    setJarvisSaving(true)
    setJarvisError(null)
    setJarvisSaved(false)
    try {
      const saved = await updateReminderPreferences({
        master_enabled: draft.master_enabled,
        task_notifications: draft.task_notifications,
        voice_reminders: draft.voice_reminders,
        daily_briefing: draft.daily_briefing,
        overdue_reminders: draft.overdue_reminders,
        upcoming_alerts: draft.upcoming_alerts,
        recurring_reminders: draft.recurring_reminders,
        morning_briefing_time: draft.morning_briefing_time,
        evening_summary_time: draft.evening_summary_time,
        lead_time_minutes: Number(draft.lead_time_minutes),
        quiet_hours_start: draft.quiet_hours_start,
        quiet_hours_end: draft.quiet_hours_end,
        max_attempts: Number(draft.max_attempts),
        repeat_interval_minutes: Number(draft.repeat_interval_minutes),
        timezone: draft.timezone,
      })
      setPrefs(saved)
      setDraft(saved)
      setJarvisSaved(true)
      const [nextUpcoming, nextOverdue, nextSummary] = await Promise.all([
        fetchUpcomingReminders(),
        fetchOverdueReminders(),
        fetchReminderSummary(),
      ])
      setUpcoming(nextUpcoming)
      setOverdue(nextOverdue)
      setSummary(nextSummary)
    } catch (err) {
      setJarvisError(err instanceof Error ? err.message : 'Failed to save reminder settings')
    } finally {
      setJarvisSaving(false)
    }
  }

  const resetJarvis = async () => {
    if (jarvisSaving) return
    setJarvisSaving(true)
    setJarvisError(null)
    setJarvisSaved(false)
    try {
      const restored = await resetReminderPreferences()
      setPrefs(restored)
      setDraft(restored)
      setResetConfirm(false)
      setJarvisSaved(true)
    } catch (err) {
      setJarvisError(err instanceof Error ? err.message : 'Failed to reset reminder settings')
    } finally {
      setJarvisSaving(false)
    }
  }

  const runReminderAction = async (id: number, action: 'snooze' | 'acknowledge' | 'dismiss') => {
    if (actionBusyId !== null) return
    setActionBusyId(id)
    setJarvisError(null)
    try {
      if (action === 'snooze') await snoozeReminder(id, 10)
      else if (action === 'acknowledge') await acknowledgeReminder(id)
      else await dismissReminder(id)
      await loadJarvis()
    } catch (err) {
      setJarvisError(err instanceof Error ? err.message : 'Could not update the reminder')
    } finally {
      setActionBusyId(null)
    }
  }

  const formatWhen = (iso: string | null | undefined) => {
    if (!iso) return '—'
    const date = new Date(iso)
    return Number.isNaN(date.getTime()) ? iso : date.toLocaleString()
  }

  const reminderEnabledKeys: { key: keyof ReminderPreferences; label: string; desc: string; icon: typeof Bell }[] = [
    { key: 'master_enabled', label: 'Jarvis Agent', desc: 'Master switch for all reminders', icon: BrainCircuit },
    { key: 'task_notifications', label: 'Task Notifications', desc: 'Local notifications for tasks', icon: Bell },
    { key: 'voice_reminders', label: 'Voice Reminders', desc: 'Spoken with Android TextToSpeech', icon: Speaker },
    { key: 'daily_briefing', label: 'Daily Briefing', desc: 'Morning and evening summaries', icon: LayoutDashboard },
    { key: 'overdue_reminders', label: 'Overdue Reminders', desc: 'Remind about overdue tasks', icon: AlertTriangle },
    { key: 'upcoming_alerts', label: 'Upcoming Deadline Alerts', desc: 'Alert before due time', icon: Calendar },
    { key: 'recurring_reminders', label: 'Recurring Reminders', desc: 'Repeat daily, weekly or monthly', icon: Repeat },
  ]

  useEffect(() => {
    let cancelled = false
    fetchDigestPreferences()
      .then((data) => {
        if (!cancelled) setDigest(data)
      })
      .catch((err) => {
        if (!cancelled) {
          setDigestError(err instanceof Error ? err.message : 'Failed to load delivery settings')
        }
      })
      .finally(() => {
        if (!cancelled) setDigestLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const persistDigest = async (patch: { enabled?: boolean; channel?: DigestChannel }) => {
    if (!digest || digestSaving) return
    const previous = digest
    const next = { ...digest, ...patch }
    setDigest(next)
    setDigestSaving(true)
    setDigestError(null)
    setDigestSaved(false)
    try {
      const saved = await saveDigestPreferences({ enabled: next.enabled, channel: next.channel })
      setDigest(saved)
      setDigestSaved(true)
    } catch (err) {
      setDigest(previous)
      setDigestError(err instanceof Error ? err.message : 'Failed to save delivery settings')
    } finally {
      setDigestSaving(false)
    }
  }

  return (
    <AppShell>
      <div className="grid gap-6 lg:grid-cols-[240px_1fr]">
        {/* Section nav */}
        <div className="flex min-w-0 gap-2 overflow-x-auto pb-2 no-scrollbar lg:flex-col lg:gap-1 lg:overflow-visible lg:pb-0">
          {sections.map((section, i) => (
            <motion.button
              key={section.id}
              initial={{ opacity: 0, x: -12 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: i * 0.04 }}
              onClick={() => setActiveSection(section.id)}
              className={cn(
                'flex shrink-0 items-center gap-2 whitespace-nowrap rounded-xl px-3.5 py-2.5 text-sm font-medium transition-all lg:w-full lg:gap-3',
                activeSection === section.id
                  ? 'border border-sky-400/20 bg-sky-400/5 text-white'
                  : 'text-muted-foreground hover:bg-white/[0.03] hover:text-white'
              )}
            >
              <section.icon className={cn('h-4 w-4', activeSection === section.id ? 'text-sky-400' : '')} />
              {section.label}
            </motion.button>
          ))}
        </div>

        {/* Content */}
        <motion.div
          key={activeSection}
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.3 }}
          className="min-w-0 space-y-6"
        >
          {/* Profile */}
          {activeSection === 'profile' && (
            <>
              <GlassCard hover={false} className="p-6">
                <h3 className="mb-1 font-semibold text-white">Profile</h3>
                <p className="mb-6 text-sm text-muted-foreground">Manage your personal information and avatar.</p>

                <div className="flex items-center gap-6">
                  <div className="relative">
                    <Avatar className="h-20 w-20 border-2 border-sky-400/20">
                      <AvatarFallback className="bg-gradient-to-br from-sky-500 to-cyan-500 text-xl font-bold text-white">
                        RJ
                      </AvatarFallback>
                    </Avatar>
                    <button className="absolute -bottom-1 -right-1 flex h-7 w-7 items-center justify-center rounded-full border border-white/10 bg-black/80 text-white">
                      <Sparkles className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  <div>
                    <h4 className="text-lg font-bold text-white">Raj Patel</h4>
                    <p className="text-sm text-muted-foreground">raj@rajos.ai</p>
                    <Badge variant="outline" className="mt-2 border-sky-400/30 bg-sky-400/10 text-sky-300">
                      <Sparkles className="mr-1 h-3 w-3" /> Pro Plan
                    </Badge>
                  </div>
                </div>

                <div className="mt-6 grid gap-4 sm:grid-cols-2">
                  <div>
                    <Label className="text-xs text-muted-foreground">Full Name</Label>
                    <Input defaultValue="Raj Patel" className="mt-1.5 border-white/10 bg-white/[0.02]" />
                  </div>
                  <div>
                    <Label className="text-xs text-muted-foreground">Email</Label>
                    <Input defaultValue="raj@rajos.ai" className="mt-1.5 border-white/10 bg-white/[0.02]" />
                  </div>
                  <div>
                    <Label className="text-xs text-muted-foreground">Role</Label>
                    <Input defaultValue="Founder & CEO" className="mt-1.5 border-white/10 bg-white/[0.02]" />
                  </div>
                  <div>
                    <Label className="text-xs text-muted-foreground">Timezone</Label>
                    <Input defaultValue="PST (UTC-8)" className="mt-1.5 border-white/10 bg-white/[0.02]" />
                  </div>
                </div>
                <div className="mt-6 flex justify-end gap-3">
                  <Button variant="outline" className="border-white/15 bg-white/[0.03] text-white hover:bg-white/[0.08]">Cancel</Button>
                  <Button className="bg-gradient-to-r from-sky-500 to-cyan-500 text-white hover:from-sky-400 hover:to-cyan-400">Save Changes</Button>
                </div>
              </GlassCard>
            </>
          )}

          {/* Daily task delivery */}
          {activeSection === 'delivery' && (
            <GlassCard hover={false} className="p-6">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <h3 className="mb-1 font-semibold text-white">Daily Task Delivery</h3>
                  <p className="text-sm text-muted-foreground">
                    Your RajOS Android app delivers today's tasks as local notifications and optional spoken announcements. No SMS or phone calls are used.
                  </p>
                </div>
                {digest?.phone && (
                  <Badge variant="outline" className="shrink-0 border-sky-400/30 bg-sky-400/10 text-sky-300">
                    <Smartphone className="mr-1 h-3 w-3" /> {digest.phone}
                  </Badge>
                )}
              </div>

              {digestLoading ? (
                <div className="mt-6 flex items-center gap-2 text-sm text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin text-sky-400" /> Loading your delivery settings…
                </div>
              ) : !digest ? (
                <div className="mt-6 flex items-start gap-2 rounded-xl border border-red-400/20 bg-red-500/5 p-4">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
                  <p className="text-xs text-red-200">{digestError || 'Could not load delivery settings.'}</p>
                </div>
              ) : (
                <>
                  {!digest.phone && (
                    <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-400/20 bg-amber-400/5 p-4">
                      <p className="flex items-center gap-2 text-xs text-amber-200">
                        <AlertCircle className="h-4 w-4 shrink-0" />
                        No phone number connected — daily delivery needs a verified number. Reminder notifications still work without a phone number.
                      </p>
                      <Link href="/auth/phone-link">
                        <Button size="sm" variant="outline" className="border-amber-400/30 bg-amber-400/10 text-amber-200 hover:bg-amber-400/20 hover:text-white">
                          Connect number
                        </Button>
                      </Link>
                    </div>
                  )}

                  <div className="mt-5 flex items-center justify-between rounded-xl border border-white/[0.06] bg-white/[0.02] p-4">
                    <div className="flex items-center gap-3">
                      <Bell className="h-4 w-4 text-sky-400" />
                      <div>
                        <p className="text-sm font-medium text-white">Daily local task delivery</p>
                        <p className="text-xs text-muted-foreground">
                          Delivered at {String(digest.hour_utc).padStart(2, '0')}:00 UTC
                          {digest.scheduler_enabled ? '' : ' — the scheduled job is disabled on this server'}
                        </p>
                      </div>
                    </div>
                    <Switch
                      checked={digest.enabled}
                      disabled={!digest.phone || digestSaving}
                      onCheckedChange={(v) => persistDigest({ enabled: v })}
                    />
                  </div>

                  <div className="mt-6">
                    <Label className="mb-3 block text-sm text-white">Delivery channel</Label>
                    <div className="grid gap-3 sm:grid-cols-3">
                      {[
                        { id: 'notifications' as DigestChannel, label: 'Notifications', desc: 'Local Android notification', icon: Bell },
                        { id: 'voice' as DigestChannel, label: 'Voice', desc: 'Spoken by Android TextToSpeech', icon: Speaker },
                        { id: 'both' as DigestChannel, label: 'Both', desc: 'Notification and spoken summary', icon: Layers },
                      ].map((option) => {
                        const active = digest.channel === option.id
                        return (
                          <button
                            key={option.id}
                            type="button"
                            disabled={!digest.enabled || digestSaving}
                            onClick={() => persistDigest({ channel: option.id })}
                            className={cn(
                              'flex flex-col items-start gap-1 rounded-xl border p-4 text-left transition-all disabled:cursor-not-allowed disabled:opacity-50',
                              active
                                ? 'border-sky-400/30 bg-sky-400/[0.06]'
                                : 'border-white/[0.06] bg-white/[0.02] hover:border-white/15'
                            )}
                          >
                            <div className="flex w-full items-center justify-between">
                              <option.icon className={cn('h-4 w-4', active ? 'text-sky-400' : 'text-muted-foreground')} />
                              {active && <Check className="h-3.5 w-3.5 text-sky-400" />}
                            </div>
                            <span className="text-sm font-medium text-white">{option.label}</span>
                            <span className="text-xs text-muted-foreground">{option.desc}</span>
                          </button>
                        )
                      })}
                    </div>
                  </div>

                  {(digestError || digestSaved) && (
                    <p className={cn('mt-4 text-xs', digestError ? 'text-red-400' : 'text-emerald-400')}>
                      {digestError || 'Delivery settings saved.'}
                    </p>
                  )}
                </>
              )}
            </GlassCard>
          )}

          {/* Jarvis Reminder Agent */}
          {activeSection === 'jarvis' && (
            <GlassCard hover={false} className="p-6">
              <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
                <div>
                  <h3 className="mb-1 font-semibold text-white">Jarvis Reminder Agent</h3>
                  <p className="text-sm text-muted-foreground">
                    Local reminders and voice announcements for your tasks. Settings are saved to your account and synced to the Android app.
                  </p>
                </div>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={loadJarvis}
                  disabled={jarvisLoading}
                  className="border-white/15 bg-white/[0.03] text-white hover:bg-white/[0.08]"
                >
                  <RefreshCw className={cn('mr-1.5 h-3.5 w-3.5', jarvisLoading && 'animate-spin')} />
                  Refresh
                </Button>
              </div>

              {jarvisLoading && !draft ? (
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Loader2 className="h-4 w-4 animate-spin text-sky-400" /> Loading reminder settings…
                </div>
              ) : !draft ? (
                <div className="rounded-xl border border-red-400/20 bg-red-500/5 p-4">
                  <div className="flex items-start gap-2">
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
                    <div className="flex-1">
                      <p className="text-xs text-red-200">{jarvisError || 'Could not load reminder settings.'}</p>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={loadJarvis}
                        className="mt-3 border-white/15 bg-white/[0.03] text-white hover:bg-white/[0.08]"
                      >
                        Try again
                      </Button>
                    </div>
                  </div>
                </div>
              ) : (
                <div className="space-y-5">
                  {/* Agent status from saved preferences */}
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/[0.06] bg-white/[0.02] p-4">
                    <div className="flex items-center gap-3">
                      <span
                        className={cn(
                          'h-2.5 w-2.5 rounded-full',
                          draft.master_enabled ? 'bg-emerald-400' : 'bg-amber-400'
                        )}
                      />
                      <div>
                        <p className="text-sm font-medium text-white">
                          {draft.master_enabled ? 'Reminder agent active' : 'Reminder agent paused'}
                        </p>
                        <p className="text-xs text-muted-foreground">
                          {draft.master_enabled
                            ? 'Upcoming task deadlines are scheduled as reminders.'
                            : 'No new reminders are scheduled while the master switch is off.'}
                        </p>
                      </div>
                    </div>
                    <Switch
                      checked={draft.master_enabled}
                      disabled={jarvisSaving}
                      onCheckedChange={(v) => {
                        setDraft((prev) => (prev ? { ...prev, master_enabled: v } : prev))
                        setJarvisSaved(false)
                      }}
                    />
                  </div>

                  {/* Real sync and reminder facts */}
                  <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    <div className="rounded-xl border border-white/[0.06] bg-white/[0.02] p-3">
                      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                        <Clock className="h-3.5 w-3.5" /> Last successful sync
                      </p>
                      <p className="mt-1 text-sm font-medium text-white">{formatWhen(summary?.last_sync_at || prefs?.last_sync_at)}</p>
                    </div>
                    <div className="rounded-xl border border-white/[0.06] bg-white/[0.02] p-3">
                      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                        <Calendar className="h-3.5 w-3.5" /> Next scheduled reminder
                      </p>
                      <p className="mt-1 text-sm font-medium text-white">{formatWhen(summary?.next_reminder)}</p>
                    </div>
                    <div className="rounded-xl border border-white/[0.06] bg-white/[0.02] p-3">
                      <p className="text-xs text-muted-foreground">Upcoming reminders</p>
                      <p className="mt-1 text-sm font-medium text-sky-300">{upcoming.length}</p>
                    </div>
                    <div className="rounded-xl border border-white/[0.06] bg-white/[0.02] p-3">
                      <p className="text-xs text-muted-foreground">Overdue reminders</p>
                      <p className="mt-1 text-sm font-medium text-red-400">{overdue.length}</p>
                    </div>
                  </div>

                  {/* Feature switches */}
                  <div>
                    <Label className="mb-3 block text-sm text-white">Reminder Controls</Label>
                    <div className="grid gap-3 sm:grid-cols-2">
                      {reminderEnabledKeys.map((option) => {
                        const checked = Boolean(draft[option.key])
                        return (
                          <div
                            key={option.key}
                            className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-white/[0.02] p-3"
                          >
                            <div className="flex items-center gap-3">
                              <option.icon className={cn('h-4 w-4', checked ? 'text-sky-400' : 'text-muted-foreground')} />
                              <div>
                                <p className="text-sm font-medium text-white">{option.label}</p>
                                <p className="text-xs text-muted-foreground">{option.desc}</p>
                              </div>
                            </div>
                            <Switch
                              checked={checked}
                              disabled={jarvisSaving}
                              onCheckedChange={(v) => {
                                setDraft((prev) => (prev ? { ...prev, [option.key]: v } : prev))
                                setJarvisSaved(false)
                              }}
                            />
                          </div>
                        )
                      })}
                    </div>
                  </div>

                  {/* Timing and limits */}
                  <div>
                    <Label className="mb-3 block text-sm text-white">Reminder Settings</Label>
                    <div className="grid gap-3 sm:grid-cols-2">
                      <div>
                        <Label className="mb-1 text-xs text-muted-foreground">Morning briefing at</Label>
                        <Input
                          type="time"
                          value={draft.morning_briefing_time}
                          disabled={jarvisSaving}
                          onChange={(e) => setDraftField('morning_briefing_time', e.target.value)}
                          className="mt-1.5 w-full border-white/10 bg-white/[0.02]"
                        />
                      </div>
                      <div>
                        <Label className="mb-1 text-xs text-muted-foreground">Evening summary at</Label>
                        <Input
                          type="time"
                          value={draft.evening_summary_time}
                          disabled={jarvisSaving}
                          onChange={(e) => setDraftField('evening_summary_time', e.target.value)}
                          className="mt-1.5 w-full border-white/10 bg-white/[0.02]"
                        />
                      </div>
                      <div>
                        <Label className="mb-1 text-xs text-muted-foreground">Default reminder lead time (minutes before)</Label>
                        <Input
                          type="number"
                          min={0}
                          max={1440}
                          value={draft.lead_time_minutes}
                          disabled={jarvisSaving}
                          onChange={(e) => setDraftField('lead_time_minutes', Number(e.target.value))}
                          className="mt-1.5 w-full border-white/10 bg-white/[0.02]"
                        />
                      </div>
                      <div>
                        <Label className="mb-1 text-xs text-muted-foreground">Max reminder attempts</Label>
                        <Input
                          type="number"
                          min={1}
                          max={20}
                          value={draft.max_attempts}
                          disabled={jarvisSaving}
                          onChange={(e) => setDraftField('max_attempts', Number(e.target.value))}
                          className="mt-1.5 w-full border-white/10 bg-white/[0.02]"
                        />
                      </div>
                      <div>
                        <Label className="mb-1 text-xs text-muted-foreground">Repeat interval after a failed attempt (minutes)</Label>
                        <Input
                          type="number"
                          min={1}
                          max={1440}
                          value={draft.repeat_interval_minutes}
                          disabled={jarvisSaving}
                          onChange={(e) => setDraftField('repeat_interval_minutes', Number(e.target.value))}
                          className="mt-1.5 w-full border-white/10 bg-white/[0.02]"
                        />
                      </div>
                      <div>
                        <Label className="mb-1 text-xs text-muted-foreground">Quiet hours start</Label>
                        <Input
                          type="time"
                          value={draft.quiet_hours_start ?? ''}
                          disabled={jarvisSaving}
                          onChange={(e) => setDraftField('quiet_hours_start', e.target.value || null)}
                          className="mt-1.5 w-full border-white/10 bg-white/[0.02]"
                        />
                      </div>
                      <div>
                        <Label className="mb-1 text-xs text-muted-foreground">Quiet hours end</Label>
                        <Input
                          type="time"
                          value={draft.quiet_hours_end ?? ''}
                          disabled={jarvisSaving}
                          onChange={(e) => setDraftField('quiet_hours_end', e.target.value || null)}
                          className="mt-1.5 w-full border-white/10 bg-white/[0.02]"
                        />
                      </div>
                      <div>
                        <Label className="mb-1 text-xs text-muted-foreground">Timezone (IANA name)</Label>
                        <Input
                          value={draft.timezone}
                          disabled={jarvisSaving}
                          placeholder="Asia/Kolkata"
                          onChange={(e) => setDraftField('timezone', e.target.value)}
                          className="mt-1.5 w-full border-white/10 bg-white/[0.02]"
                        />
                      </div>
                    </div>
                  </div>

                  {/* Upcoming reminders */}
                  <div>
                    <Label className="mb-3 block text-sm text-white">Upcoming Reminders</Label>
                    <div className="space-y-2">
                      {upcoming.length === 0 ? (
                        <p className="rounded-xl border border-white/[0.06] bg-white/[0.02] p-3 text-xs text-muted-foreground">
                          No upcoming reminders.
                        </p>
                      ) : (
                        upcoming.slice(0, 8).map((reminder) => (
                          <div
                            key={reminder.id}
                            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-white/[0.06] bg-white/[0.02] p-3"
                          >
                            <div className="min-w-0">
                              <p className="truncate text-sm text-white">{reminder.message}</p>
                              <p className="text-xs text-muted-foreground">
                                {formatWhen(reminder.trigger_time)} · {reminder.kind}
                                {reminder.task_title ? ` · ${reminder.task_title}` : ''}
                              </p>
                            </div>
                            <div className="flex shrink-0 gap-2">
                              <Button
                                size="sm"
                                variant="outline"
                                disabled={actionBusyId !== null || jarvisSaving}
                                onClick={() => runReminderAction(reminder.id, 'snooze')}
                                className="border-white/15 bg-white/[0.03] text-xs text-white hover:bg-white/[0.08]"
                              >
                                Snooze 10m
                              </Button>
                              <Button
                                size="sm"
                                variant="ghost"
                                disabled={actionBusyId !== null || jarvisSaving}
                                onClick={() => runReminderAction(reminder.id, 'dismiss')}
                                className="text-xs text-red-400 hover:bg-red-500/10 hover:text-red-300"
                              >
                                Dismiss
                              </Button>
                            </div>
                          </div>
                        ))
                      )}
                    </div>
                  </div>

                  {/* Overdue reminders */}
                  <div>
                    <Label className="mb-3 block text-sm text-white">Overdue Reminders</Label>
                    <div className="space-y-2">
                      {overdue.length === 0 ? (
                        <p className="rounded-xl border border-white/[0.06] bg-white/[0.02] p-3 text-xs text-muted-foreground">
                          No overdue reminders.
                        </p>
                      ) : (
                        overdue.slice(0, 8).map((reminder) => (
                          <div
                            key={reminder.id}
                            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-400/15 bg-red-500/[0.03] p-3"
                          >
                            <div className="min-w-0">
                              <p className="truncate text-sm text-white">{reminder.message}</p>
                              <p className="text-xs text-red-300/80">
                                Was due {formatWhen(reminder.trigger_time)}
                                {reminder.task_title ? ` · ${reminder.task_title}` : ''}
                              </p>
                            </div>
                            <div className="flex shrink-0 gap-2">
                              <Button
                                size="sm"
                                variant="outline"
                                disabled={actionBusyId !== null || jarvisSaving}
                                onClick={() => runReminderAction(reminder.id, 'snooze')}
                                className="border-white/15 bg-white/[0.03] text-xs text-white hover:bg-white/[0.08]"
                              >
                                Snooze 10m
                              </Button>
                              <Button
                                size="sm"
                                variant="outline"
                                disabled={actionBusyId !== null || jarvisSaving}
                                onClick={() => runReminderAction(reminder.id, 'acknowledge')}
                                className="border-emerald-400/30 bg-emerald-400/10 text-xs text-emerald-300 hover:bg-emerald-400/20"
                              >
                                Acknowledge
                              </Button>
                              <Button
                                size="sm"
                                variant="ghost"
                                disabled={actionBusyId !== null || jarvisSaving}
                                onClick={() => runReminderAction(reminder.id, 'dismiss')}
                                className="text-xs text-red-400 hover:bg-red-500/10 hover:text-red-300"
                              >
                                Dismiss
                              </Button>
                            </div>
                          </div>
                        ))
                      )}
                    </div>
                  </div>

                  {/* Reminder activity / history */}
                  <div>
                    <Label className="mb-3 block text-sm text-white">Reminder Activity</Label>
                    <div className="space-y-2">
                      {history.length === 0 ? (
                        <p className="rounded-xl border border-white/[0.06] bg-white/[0.02] p-3 text-xs text-muted-foreground">
                          No reminder activity yet. Create a task with a due date to schedule a reminder.
                        </p>
                      ) : (
                        history.slice(0, 10).map((reminder) => (
                          <div
                            key={reminder.id}
                            className="flex items-center justify-between gap-3 rounded-xl border border-white/[0.06] bg-white/[0.02] p-3"
                          >
                            <div className="min-w-0">
                              <p className="truncate text-xs text-white">{reminder.message}</p>
                              <p className="text-[11px] text-muted-foreground">
                                {formatWhen(reminder.trigger_time)}
                                {reminder.task_title ? ` · ${reminder.task_title}` : ''}
                              </p>
                            </div>
                            <Badge variant="outline" className="shrink-0 border-white/15 bg-white/5 text-[10px] text-muted-foreground">
                              {reminder.status}
                            </Badge>
                          </div>
                        ))
                      )}
                    </div>
                  </div>

                  {(jarvisError || jarvisSaved) && (
                    <p className={cn('flex items-center gap-1.5 text-xs', jarvisError ? 'text-red-400' : 'text-emerald-400')}>
                      {jarvisError ? (
                        <AlertCircle className="h-3.5 w-3.5" />
                      ) : (
                        <CheckCircle2 className="h-3.5 w-3.5" />
                      )}
                      {jarvisError || 'Reminder settings saved.'}
                    </p>
                  )}

                  <div className="flex flex-wrap items-center justify-end gap-3">
                    {resetConfirm ? (
                      <>
                        <span className="text-xs text-amber-300">Reset all reminder settings to defaults?</span>
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={jarvisSaving}
                          onClick={() => setResetConfirm(false)}
                          className="border-white/15 bg-white/[0.03] text-white hover:bg-white/[0.08]"
                        >
                          Cancel
                        </Button>
                        <Button
                          size="sm"
                          disabled={jarvisSaving}
                          onClick={resetJarvis}
                          className="bg-red-500/80 text-white hover:bg-red-500"
                        >
                          {jarvisSaving ? 'Resetting…' : 'Confirm reset'}
                        </Button>
                      </>
                    ) : (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={jarvisSaving}
                        onClick={() => setResetConfirm(true)}
                        className="border-white/15 bg-white/[0.03] text-white hover:bg-white/[0.08]"
                      >
                        Reset settings
                      </Button>
                    )}
                    <Button
                      onClick={saveJarvis}
                      disabled={jarvisSaving || !draft}
                      className="bg-gradient-to-r from-sky-500 to-cyan-500 text-white hover:from-sky-400 hover:to-cyan-400"
                    >
                      {jarvisSaving ? (
                        <>
                          <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> Saving…
                        </>
                      ) : (
                        'Save settings'
                      )}
                    </Button>
                  </div>
                </div>
              )}
            </GlassCard>
          )}

          {/* AI Models */}
          {activeSection === 'models' && (
            <GlassCard hover={false} className="p-6">
              <h3 className="mb-1 font-semibold text-white">AI Model Configuration</h3>
              <p className="mb-6 text-sm text-muted-foreground">Enable models, set your default, and configure smart routing.</p>

              <div className="space-y-3">
                {llmModels.map((model) => (
                  <div
                    key={model.id}
                    className={cn(
                      'flex items-center gap-4 rounded-xl border p-4 transition-all',
                      enabledModels[model.id]
                        ? 'border-sky-400/20 bg-sky-400/[0.03]'
                        : 'border-white/[0.06] bg-white/[0.02]'
                    )}
                  >
                    <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-white/10 bg-gradient-to-br from-sky-500/20 to-cyan-500/10">
                      <Cpu className="h-5 w-5 text-sky-400" />
                    </div>
                    <div className="flex-1">
                      <div className="flex items-center gap-2">
                        <span className="font-medium text-white">{model.name}</span>
                        <span className="rounded bg-white/5 px-1.5 py-0.5 text-[10px] text-muted-foreground">{model.provider}</span>
                        {defaultModel === model.id && (
                          <Badge variant="outline" className="border-emerald-400/30 bg-emerald-400/10 text-emerald-300 text-[10px]">Default</Badge>
                        )}
                      </div>
                      <p className="text-xs text-muted-foreground">
                        {model.contextWindow} context · ${model.costPerMTok}/MTok · {model.latency} · {model.strengths.join(', ')}
                      </p>
                    </div>
                    <div className="flex items-center gap-3">
                      {enabledModels[model.id] && (
                        <button
                          onClick={() => setDefaultModel(model.id)}
                          className={cn(
                            'rounded-lg border px-3 py-1.5 text-xs font-medium transition-all',
                            defaultModel === model.id
                              ? 'border-emerald-400/30 bg-emerald-400/10 text-emerald-300'
                              : 'border-white/10 bg-white/[0.02] text-muted-foreground hover:text-white'
                          )}
                        >
                          Set Default
                        </button>
                      )}
                      <Switch
                        checked={enabledModels[model.id]}
                        onCheckedChange={(v) => setEnabledModels((p) => ({ ...p, [model.id]: v }))}
                      />
                    </div>
                  </div>
                ))}
              </div>

              <div className="mt-6 rounded-xl border border-sky-400/20 bg-sky-400/[0.03] p-4">
                <div className="flex items-center gap-2">
                  <Zap className="h-4 w-4 text-sky-400" />
                  <span className="text-sm font-medium text-white">Smart Routing</span>
                  <Switch defaultChecked />
                </div>
                <p className="mt-2 text-xs text-muted-foreground">
                  RajOS automatically routes each request to the best model based on task type, context length, and cost. Fallback activates if a model times out.
                </p>
              </div>
            </GlassCard>
          )}

          {/* API Keys */}
          {activeSection === 'api-keys' && (
            <GlassCard hover={false} className="p-6">
              <h3 className="mb-1 font-semibold text-white">API Keys</h3>
              <p className="mb-6 text-sm text-muted-foreground">Connect your LLM provider accounts. Keys are encrypted and never exposed.</p>

              <div className="space-y-3">
                {[{ id: 'openai', name: 'OpenAI', key: 'sk-proj-9f2a...c4e8', connected: true }, { id: 'anthropic', name: 'Anthropic', key: 'sk-ant-3b7c...d9f1', connected: true }, { id: 'google', name: 'Google AI', key: 'AIzaSyH4k2...mN8pQ', connected: true }, { id: 'mistral', name: 'Mistral', key: '—', connected: false }].map((provider) => (
                  <div key={provider.id} className="flex items-center gap-4 rounded-xl border border-white/[0.06] bg-white/[0.02] p-4">
                    <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-white/10 bg-white/[0.02]">
                      <Key className="h-5 w-5 text-sky-400" />
                    </div>
                    <div className="flex-1">
                      <div className="flex items-center gap-2">
                        <span className="font-medium text-white">{provider.name}</span>
                        {provider.connected ? (
                          <Badge variant="outline" className="border-emerald-400/30 bg-emerald-400/10 text-emerald-300 text-[10px]">
                            <Check className="mr-1 h-2.5 w-2.5" /> Connected
                          </Badge>
                        ) : (
                          <Badge variant="outline" className="border-white/15 bg-white/5 text-muted-foreground text-[10px]">Not connected</Badge>
                        )}
                      </div>
                      <div className="mt-1 flex items-center gap-2">
                        <code className="font-mono text-xs text-muted-foreground">
                          {showKeys[provider.id] ? provider.key : '••••••••••••••••'}
                        </code>
                        {provider.connected && (
                          <button onClick={() => toggleKey(provider.id)} className="text-muted-foreground hover:text-white">
                            {showKeys[provider.id] ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                          </button>
                        )}
                      </div>
                    </div>
                    <Button size="sm" variant="outline" className="border-white/15 bg-white/[0.03] text-white hover:bg-white/[0.08]">
                      {provider.connected ? 'Update' : 'Connect'}
                    </Button>
                  </div>
                ))}
              </div>
            </GlassCard>
          )}

          {/* Security */}
          {activeSection === 'security' && (
            <>
              <GlassCard hover={false} className="p-6">
                <h3 className="mb-1 font-semibold text-white">Security</h3>
                <p className="mb-6 text-sm text-muted-foreground">Protect your account and data.</p>

                <div className="space-y-4">
                  {[{ label: 'Two-Factor Authentication', desc: 'Require a verification code at sign-in', enabled: true }, { label: 'Biometric Lock', desc: 'Lock RajOS with fingerprint or face ID', enabled: true }, { label: 'Session Timeout', desc: 'Auto-sign-out after 30 minutes of inactivity', enabled: false }, { label: 'Audit Logging', desc: 'Track all AI actions and data access', enabled: true }, { label: 'Data Encryption at Rest', desc: 'AES-256 encryption for stored data', enabled: true }].map((item) => (
                    <div key={item.label} className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-white/[0.02] p-4">
                      <div className="flex items-center gap-3">
                        <Shield className="h-4 w-4 text-sky-400" />
                        <div>
                          <p className="text-sm font-medium text-white">{item.label}</p>
                          <p className="text-xs text-muted-foreground">{item.desc}</p>
                        </div>
                      </div>
                      <Switch defaultChecked={item.enabled} />
                    </div>
                  ))}
                </div>
              </GlassCard>

              <GlassCard hover={false} className="p-6">
                <h3 className="mb-1 font-semibold text-white">Active Sessions</h3>
                <p className="mb-4 text-sm text-muted-foreground">Devices currently signed in to your account.</p>
                <div className="space-y-3">
                  {[{ device: 'MacBook Pro · Chrome', location: 'San Francisco, CA', current: true }, { device: 'iPhone 15 Pro · Safari', location: 'San Francisco, CA', current: false }].map((session) => (
                    <div key={session.device} className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-white/[0.02] p-4">
                      <div className="flex items-center gap-3">
                        <Monitor className="h-4 w-4 text-muted-foreground" />
                        <div>
                          <p className="text-sm font-medium text-white">{session.device}</p>
                          <p className="text-xs text-muted-foreground">{session.location}</p>
                        </div>
                      </div>
                      {session.current ? (
                        <Badge variant="outline" className="border-emerald-400/30 bg-emerald-400/10 text-emerald-300">Current</Badge>
                      ) : (
                        <Button size="sm" variant="ghost" className="text-red-400 hover:bg-red-500/10 hover:text-red-300">Revoke</Button>
                      )}
                    </div>
                  ))}
                </div>
              </GlassCard>
            </>
          )}

          {/* Appearance */}
          {activeSection === 'appearance' && (
            <GlassCard hover={false} className="p-6">
              <h3 className="mb-1 font-semibold text-white">Appearance</h3>
              <p className="mb-6 text-sm text-muted-foreground">Customize how RajOS looks.</p>

              <div>
                <Label className="mb-3 block text-sm text-white">Theme</Label>
                <div className="grid grid-cols-3 gap-3">
                  {[{ id: 'dark', label: 'Dark', icon: Moon, active: true }, { id: 'light', label: 'Light', icon: Sun, active: false }, { id: 'system', label: 'System', icon: Monitor, active: false }].map((theme) => (
                    <button
                      key={theme.id}
                      className={cn(
                        'flex flex-col items-center gap-2 rounded-xl border p-4 transition-all',
                        theme.active
                          ? 'border-sky-400/30 bg-sky-400/5'
                          : 'border-white/[0.06] bg-white/[0.02] hover:border-white/15'
                      )}
                    >
                      <theme.icon className={cn('h-5 w-5', theme.active ? 'text-sky-400' : 'text-muted-foreground')} />
                      <span className="text-sm font-medium text-white">{theme.label}</span>
                      {theme.active && <Check className="absolute top-2 right-2 h-3.5 w-3.5 text-sky-400" />}
                    </button>
                  ))}
                </div>
              </div>

              <div className="mt-6">
                <Label className="mb-3 block text-sm text-white">Accent Color</Label>
                <div className="flex gap-3">
                  {['#38bdf8', '#22d3ee', '#34d399', '#a78bfa', '#fbbf24', '#fb7185'].map((color, i) => (
                    <button
                      key={color}
                      className={cn(
                        'h-10 w-10 rounded-xl border-2 transition-all',
                        i === 0 ? 'border-white scale-110' : 'border-transparent hover:scale-105'
                      )}
                      style={{ background: color }}
                    />
                  ))}
                </div>
              </div>

              <div className="mt-6 space-y-4">
                {[{ label: 'Reduced Motion', desc: 'Minimize animations and transitions', enabled: false }, { label: 'Glassmorphism Effects', desc: 'Enable frosted glass blur on panels', enabled: true }, { label: 'Compact Mode', desc: 'Reduce spacing for more content per screen', enabled: false }].map((item) => (
                  <div key={item.label} className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-white/[0.02] p-4">
                    <div>
                      <p className="text-sm font-medium text-white">{item.label}</p>
                      <p className="text-xs text-muted-foreground">{item.desc}</p>
                    </div>
                    <Switch defaultChecked={item.enabled} />
                  </div>
                ))}
              </div>
            </GlassCard>
          )}

          {/* Preferences */}
          {activeSection === 'preferences' && (
            <GlassCard hover={false} className="p-6">
              <h3 className="mb-1 font-semibold text-white">Preferences</h3>
              <p className="mb-6 text-sm text-muted-foreground">Configure how your AI operating system behaves.</p>

              <div className="space-y-4">
                {[{ label: 'Proactive Suggestions', desc: 'RajOS suggests actions based on your patterns', icon: Sparkles, enabled: true }, { label: 'Auto-Save Conversations', desc: 'Automatically store all chat history to memory', icon: BrainCircuit, enabled: true }, { label: 'Real-time Agent Monitoring', desc: 'Show live agent activity in the sidebar', icon: Zap, enabled: true }, { label: 'Smart Notifications', desc: 'Only notify for high-priority agent events', icon: Bell, enabled: true }, { label: 'Auto-Index Uploads', desc: 'Automatically add uploaded files to knowledge base', icon: Globe, enabled: true }, { label: 'Memory Retention', desc: 'Keep memories indefinitely (disable for 90-day limit)', icon: BrainCircuit, enabled: true }].map((item) => (
                  <div key={item.label} className="flex items-center justify-between rounded-xl border border-white/[0.06] bg-white/[0.02] p-4">
                    <div className="flex items-center gap-3">
                      <item.icon className="h-4 w-4 text-sky-400" />
                      <div>
                        <p className="text-sm font-medium text-white">{item.label}</p>
                        <p className="text-xs text-muted-foreground">{item.desc}</p>
                      </div>
                    </div>
                    <Switch defaultChecked={item.enabled} />
                  </div>
                ))}
              </div>

              <div className="mt-6 flex justify-end">
                <Button className="bg-gradient-to-r from-sky-500 to-cyan-500 text-white hover:from-sky-400 hover:to-cyan-400">Save Preferences</Button>
              </div>
            </GlassCard>
          )}
        </motion.div>
      </div>
    </AppShell>
  )
}