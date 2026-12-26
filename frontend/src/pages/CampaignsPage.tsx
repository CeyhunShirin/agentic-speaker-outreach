import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Box, Button, Card, CardContent, Chip, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, MenuItem, Snackbar, Stack, TextField, Typography } from '@mui/material'
import AddRoundedIcon from '@mui/icons-material/AddRounded'
import SearchRoundedIcon from '@mui/icons-material/SearchRounded'
import EditRoundedIcon from '@mui/icons-material/EditRounded'
import EventRoundedIcon from '@mui/icons-material/EventRounded'
import PlaceRoundedIcon from '@mui/icons-material/PlaceRounded'
import { api } from '../api/client'
import type { Campaign, CampaignInput } from '../types'
import { PageHeader } from '../components/PageHeader'
import { EmptyBlock, ErrorBlock, LoadingBlock } from '../components/Feedback'
import { formatDate } from '../utils'

type FormState = Omit<CampaignInput, 'area_quotas'> & { areas: string; titles: string; levels: string; locations: string; followups: string; quotas: string; quota: number }
const emptyForm: FormState = { name: 'AI Summit 3', description: '', event_date: '', location: '', target_areas: [], target_titles: [], seniorities: [], target_locations: [], signature: '', followup_days: [5, 10], areas: '', titles: '', levels: 'Direktör, VP, C-Level, Kurucu', locations: 'İstanbul, Türkiye', followups: '5, 10', quotas: '', quota: 20 }
const split = (value: string) => value.split(',').map((part) => part.trim()).filter(Boolean)

function toForm(campaign?: Campaign): FormState {
  if (!campaign) return emptyForm
  return { ...campaign, areas: campaign.target_areas.join(', '), titles: campaign.target_titles.join(', '), levels: campaign.seniorities.join(', '), locations: campaign.target_locations.join(', '), followups: campaign.followup_days.join(', '), quotas: Object.entries(campaign.area_quotas ?? {}).map(([area, quota]) => `${area}:${quota}`).join(', '), quota: Math.max(1, ...Object.values(campaign.area_quotas ?? {})) }
}

export function CampaignsPage() {
  const queryClient = useQueryClient()
  const campaigns = useQuery({ queryKey: ['campaigns'], queryFn: api.campaigns })
  const [editing, setEditing] = useState<Campaign | undefined>()
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState<FormState>(emptyForm)
  const [notice, setNotice] = useState('')

  const save = useMutation({
    mutationFn: () => {
      const areas = split(form.areas)
      const customQuotas = Object.fromEntries(split(form.quotas).map((entry) => { const separator = entry.lastIndexOf(':'); return separator > 0 ? [entry.slice(0, separator).trim(), Number(entry.slice(separator + 1))] : ['', Number.NaN] }).filter(([area, quota]) => Boolean(area) && Number.isInteger(quota) && Number(quota) > 0)) as Record<string, number>
      const payload: CampaignInput = { name: form.name, description: form.description, event_date: form.event_date || null, location: form.location, target_areas: areas, target_titles: split(form.titles), seniorities: split(form.levels), target_locations: split(form.locations), area_quotas: Object.fromEntries(areas.map((area) => [area, customQuotas[area] ?? form.quota])), signature: form.signature, followup_days: split(form.followups).map(Number).filter(Number.isFinite) }
      return editing ? api.updateCampaign(editing.campaign_id, payload) : api.createCampaign(payload)
    },
    onSuccess: () => { setOpen(false); setNotice(editing ? 'Kampanya güncellendi.' : 'Kampanya oluşturuldu.'); void queryClient.invalidateQueries({ queryKey: ['campaigns'] }) },
  })
  const discover = useMutation({ mutationFn: (id: string) => api.searchCandidates(id), onSuccess: () => setNotice('Aday keşfi arka planda başlatıldı.') })

  const sorted = useMemo(() => [...(campaigns.data ?? [])].sort((a, b) => (b.created_at ?? '').localeCompare(a.created_at ?? '')), [campaigns.data])
  const showForm = (campaign?: Campaign) => { setEditing(campaign); setForm(toForm(campaign)); setOpen(true) }

  return <>
    <PageHeader eyebrow="KAMPANYA YÖNETİMİ" title="Summit ve hedefler" description="Aday keşfinin kapsamını, konuşmacı profillerini ve takip takvimini yönetin." actions={<Button variant="contained" startIcon={<AddRoundedIcon />} onClick={() => showForm()}>Yeni kampanya</Button>} />
    {campaigns.isLoading ? <LoadingBlock /> : campaigns.isError ? <ErrorBlock error={campaigns.error} retry={() => void campaigns.refetch()} /> : !sorted.length ? <Card><EmptyBlock title="İlk kampanyanızı oluşturun" description="Summit bilgilerini ve hedef konuşmacı alanlarını tanımlayarak başlayın." action={<Button variant="contained" onClick={() => showForm()}>Kampanya oluştur</Button>} /></Card> :
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', xl: 'repeat(2, minmax(0,1fr))' }, gap: 2 }}>
        {sorted.map((campaign) => <Card key={campaign.campaign_id}><CardContent sx={{ p: 2.7 }}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 2 }}><Box><Typography variant="h2">{campaign.name}</Typography><Typography color="text.secondary" sx={{ mt: .6 }}>{campaign.description || 'Açıklama eklenmemiş.'}</Typography></Box><IconButton onClick={() => showForm(campaign)} sx={{ alignSelf: 'flex-start' }}><EditRoundedIcon /></IconButton></Box>
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2.5} sx={{ mt: 2.2, color: 'text.secondary' }}><Box sx={{ display: 'flex', gap: .7, alignItems: 'center' }}><EventRoundedIcon fontSize="small" /><Typography variant="body2">{formatDate(campaign.event_date)}</Typography></Box><Box sx={{ display: 'flex', gap: .7, alignItems: 'center' }}><PlaceRoundedIcon fontSize="small" /><Typography variant="body2">{campaign.location}</Typography></Box></Stack>
          <Box sx={{ mt: 2.2 }}><Typography variant="caption" color="text.secondary" fontWeight={700}>HEDEF ALANLAR</Typography><Stack direction="row" gap={.8} flexWrap="wrap" sx={{ mt: .8 }}>{campaign.target_areas.map((area) => <Chip key={area} label={`${area}${campaign.area_quotas?.[area] ? ` · ${campaign.area_quotas[area]}` : ''}`} size="small" />)}</Stack></Box>
          <Box sx={{ mt: 2.4, display: 'flex', justifyContent: 'space-between', alignItems: 'center', borderTop: '1px solid #EDF0F5', pt: 2 }}><Typography variant="body2" color="text.secondary">Takip: {campaign.followup_days.map((day) => `${day}. gün`).join(' · ')}</Typography><Button variant="contained" color="secondary" startIcon={<SearchRoundedIcon />} disabled={discover.isPending} onClick={() => discover.mutate(campaign.campaign_id)}>Aday keşfet</Button></Box>
        </CardContent></Card>)}
      </Box>}

    <Dialog open={open} onClose={() => setOpen(false)} fullWidth maxWidth="md">
      <DialogTitle>{editing ? 'Kampanyayı düzenle' : 'Yeni kampanya'}</DialogTitle>
      <DialogContent dividers><Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 2, pt: .5 }}>
        <TextField label="Summit adı" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <TextField label="Tarih" type="date" slotProps={{ inputLabel: { shrink: true } }} value={form.event_date} onChange={(e) => setForm({ ...form, event_date: e.target.value })} />
        <TextField label="Yer" value={form.location} onChange={(e) => setForm({ ...form, location: e.target.value })} />
        <TextField label="Alan başına aday kotası" type="number" value={form.quota} onChange={(e) => setForm({ ...form, quota: Number(e.target.value) })} />
        <TextField label="Özel alan kotaları" helperText="Örn. Yapay Zekâ:20, Sağlık:10" value={form.quotas} onChange={(e) => setForm({ ...form, quotas: e.target.value })} />
        <TextField sx={{ gridColumn: { sm: '1 / -1' } }} label="Açıklama" multiline minRows={2} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        <TextField label="Hedef alanlar" helperText="Virgülle ayırın" value={form.areas} onChange={(e) => setForm({ ...form, areas: e.target.value })} />
        <TextField label="Hedef unvanlar" helperText="Virgülle ayırın" value={form.titles} onChange={(e) => setForm({ ...form, titles: e.target.value })} />
        <TextField label="Kıdem seviyeleri" value={form.levels} onChange={(e) => setForm({ ...form, levels: e.target.value })} />
        <TextField label="Hedef lokasyonlar" value={form.locations} onChange={(e) => setForm({ ...form, locations: e.target.value })} />
        <TextField label="Takip günleri" helperText="Örn. 5, 10" value={form.followups} onChange={(e) => setForm({ ...form, followups: e.target.value })} />
        <TextField label="İmza" select value={form.signature} onChange={(e) => setForm({ ...form, signature: e.target.value })}><MenuItem value="">İmza seçilmedi</MenuItem><MenuItem value="AI Summit Ekibi">AI Summit Ekibi</MenuItem></TextField>
      </Box>{save.isError && <Alert severity="error" sx={{ mt: 2 }}>{save.error.message}</Alert>}</DialogContent>
      <DialogActions><Button onClick={() => setOpen(false)}>Vazgeç</Button><Button variant="contained" disabled={save.isPending || !form.name} onClick={() => save.mutate()}>{save.isPending ? 'Kaydediliyor…' : 'Kaydet'}</Button></DialogActions>
    </Dialog>
    <Snackbar open={!!notice} autoHideDuration={3500} onClose={() => setNotice('')} message={notice} />
  </>
}
