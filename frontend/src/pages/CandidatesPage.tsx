import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Avatar, Box, Button, Card, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControl, InputAdornment, InputLabel, MenuItem, Select, Snackbar, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TextField, Tooltip, Typography } from '@mui/material'
import SearchRoundedIcon from '@mui/icons-material/SearchRounded'
import StarBorderRoundedIcon from '@mui/icons-material/StarBorderRounded'
import StarRoundedIcon from '@mui/icons-material/StarRounded'
import AutoAwesomeRoundedIcon from '@mui/icons-material/AutoAwesomeRounded'
import MailOutlineRoundedIcon from '@mui/icons-material/MailOutlineRounded'
import LinkedInIcon from '@mui/icons-material/LinkedIn'
import ArrowForwardRoundedIcon from '@mui/icons-material/ArrowForwardRounded'
import { api } from '../api/client'
import type { Candidate, Channel, Communication, Job } from '../types'
import { PageHeader } from '../components/PageHeader'
import { EmptyBlock, ErrorBlock, LoadingBlock } from '../components/Feedback'
import { StatusChip } from '../components/StatusChip'
import { CandidateDrawer } from '../components/CandidateDrawer'
import { initials } from '../utils'

const flowStatuses = ['', 'YENİ', 'KISA LİSTE', 'ENRICH EDİLDİ', 'TASLAK HAZIR', 'ONAY BEKLİYOR', 'GÖNDERİLDİ', 'MANUEL İNCELEME', 'TAMAMLANDI', 'HATA']

export function CandidatesPage() {
  const queryClient = useQueryClient()
  const [discoveryJobId, setDiscoveryJobId] = useState(() => new URLSearchParams(window.location.search).get('job') ?? '')
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const [responseStatus, setResponseStatus] = useState('')
  const [area, setArea] = useState('')
  const [selected, setSelected] = useState<Candidate>()
  const [draftCandidate, setDraftCandidate] = useState<Candidate>()
  const [channel, setChannel] = useState<Channel>('E-POSTA')
  const [messageType, setMessageType] = useState<Communication['message_type']>('İLK DAVET')
  const [notice, setNotice] = useState('')
  const candidates = useQuery({
    queryKey: ['candidates', search, status, responseStatus],
    queryFn: () => api.candidates({ search, status, response_status: responseStatus }),
  })
  const discoveryJob = useQuery({
    queryKey: ['job', discoveryJobId],
    queryFn: () => api.job(discoveryJobId),
    enabled: Boolean(discoveryJobId),
    refetchInterval: (query) => ['success', 'failure', 'failed'].includes(String(query.state.data?.status ?? '').toLowerCase()) ? false : 2000,
  })
  useEffect(() => {
    const jobStatus = String(discoveryJob.data?.status ?? '').toLowerCase()
    if (!['success', 'failure', 'failed'].includes(jobStatus)) return
    void queryClient.invalidateQueries({ queryKey: ['candidates'] })
    window.history.replaceState({}, '', window.location.pathname)
    setDiscoveryJobId('')
    setNotice(jobStatus === 'success' ? 'Aday keşfi tamamlandı.' : 'Aday keşfi tamamlanamadı.')
  }, [discoveryJob.data?.status, queryClient])
  const rows = useMemo(() => (candidates.data?.items ?? []).filter((item) => !area || item.area === area), [candidates.data, area])
  const areas = useMemo(() => [...new Set((candidates.data?.items ?? []).map((item) => item.area).filter(Boolean))].sort(), [candidates.data])

  const action = useMutation({
    mutationFn: ({ kind, candidate }: { kind: 'shortlist' | 'unshortlist' | 'enrich'; candidate: Candidate }): Promise<Candidate | Job> => kind === 'shortlist' ? api.shortlist(candidate.candidate_id) : kind === 'unshortlist' ? api.removeFromShortlist(candidate.candidate_id) : api.enrich(candidate.candidate_id),
    onSuccess: (_, input) => { setNotice(input.kind === 'shortlist' ? 'Aday kısa listeye alındı; e-posta aranıyor ve davet taslağı hazırlanacak.' : input.kind === 'unshortlist' ? 'Aday kısa listeden çıkarıldı.' : 'E-posta aranıyor.'); void queryClient.invalidateQueries({ queryKey: ['candidates'] }) },
  })
  const draft = useMutation({
    mutationFn: () => api.createDraft(draftCandidate!.candidate_id, { channel, message_type: messageType }),
    onSuccess: () => { setDraftCandidate(undefined); setNotice('Kişiselleştirilmiş taslak hazırlanıyor.'); void queryClient.invalidateQueries() },
  })
  const openDraft = (candidate: Candidate) => {
    setChannel('E-POSTA')
    setMessageType('İLK DAVET')
    setDraftCandidate(candidate)
  }

  return <>
    <PageHeader eyebrow="ADAY HAVUZU" title="Konuşmacılar" description="Adayları değerlendirin, kısa listeye alın ve iletişim akışını başlatın." />
    {discoveryJobId && !['success', 'failure', 'failed'].includes(String(discoveryJob.data?.status ?? '').toLowerCase()) && <Alert severity="info" sx={{ mb: 2 }}>Adaylar aranıyor ve puanlanıyor; sonuçlar tamamlandığında bu sayfa otomatik yenilenecek.</Alert>}
    <Card sx={{ mb: 2, p: 1.5 }}><Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: 'minmax(240px,1fr) 190px 190px 190px' }, gap: 1.2 }}>
      <TextField size="small" placeholder="İsim, unvan veya kurum ara" value={search} onChange={(e) => setSearch(e.target.value)} slotProps={{ input: { startAdornment: <InputAdornment position="start"><SearchRoundedIcon color="action" /></InputAdornment> } }} />
      <FormControl size="small"><InputLabel>Akış durumu</InputLabel><Select inputProps={{ 'aria-label': 'Akış durumu' }} label="Akış durumu" value={status} onChange={(e) => setStatus(e.target.value)}>{flowStatuses.map((item) => <MenuItem key={item || 'all'} value={item}>{item || 'Tüm durumlar'}</MenuItem>)}</Select></FormControl>
      <FormControl size="small"><InputLabel>Yanıt durumu</InputLabel><Select inputProps={{ 'aria-label': 'Yanıt durumu' }} label="Yanıt durumu" value={responseStatus} onChange={(e) => setResponseStatus(e.target.value)}><MenuItem value="">Tüm yanıtlar</MenuItem><MenuItem value="ULAŞILMADI">Ulaşılmadı</MenuItem><MenuItem value="CEVAP BEKLENİYOR">Cevap bekleniyor</MenuItem><MenuItem value="OLUMLU">Olumlu</MenuItem><MenuItem value="OLUMSUZ">Olumsuz</MenuItem></Select></FormControl>
      <FormControl size="small"><InputLabel>Uzmanlık alanı</InputLabel><Select inputProps={{ 'aria-label': 'Uzmanlık alanı' }} label="Uzmanlık alanı" value={area} onChange={(e) => setArea(e.target.value)}><MenuItem value="">Tüm alanlar</MenuItem>{areas.map((item) => <MenuItem key={item} value={item}>{item}</MenuItem>)}</Select></FormControl>
    </Box></Card>
    {candidates.isLoading ? <LoadingBlock /> : candidates.isError ? <ErrorBlock error={candidates.error} retry={() => void candidates.refetch()} /> :
      <Card><TableContainer className="scrollbar"><Table sx={{ minWidth: 1050 }}>
        <TableHead><TableRow><TableCell>Konuşmacı</TableCell><TableCell>Alan</TableCell><TableCell align="center">Uyum</TableCell><TableCell>Akış</TableCell><TableCell>Yanıt</TableCell><TableCell>İletişim</TableCell><TableCell align="right">Aksiyon</TableCell></TableRow></TableHead>
        <TableBody>{rows.map((candidate) => <TableRow hover key={candidate.candidate_id} sx={{ cursor: 'pointer' }} onClick={() => setSelected(candidate)}>
          <TableCell><Box sx={{ display: 'flex', alignItems: 'center', gap: 1.3 }}><Avatar sx={{ width: 38, height: 38, bgcolor: candidate.fit_score && candidate.fit_score >= 80 ? 'primary.main' : '#AAB1C3', fontSize: 13, fontWeight: 800 }}>{initials(candidate.first_name, candidate.last_name)}</Avatar><Box><Typography fontWeight={750}>{candidate.first_name} {candidate.last_name}</Typography><Typography variant="caption" color="text.secondary">{candidate.title} · {candidate.organization}</Typography></Box></Box></TableCell>
          <TableCell><Chip variant="outlined" size="small" label={candidate.area || 'Belirtilmemiş'} /></TableCell>
          <TableCell align="center"><Typography fontWeight={800} color={(candidate.fit_score ?? 0) >= 75 ? 'success.main' : 'text.primary'}>{candidate.fit_score ?? 0}</Typography></TableCell>
          <TableCell><StatusChip value={candidate.workflow_status} /></TableCell><TableCell><StatusChip value={candidate.response_status} /></TableCell>
          <TableCell><Stack direction="row" spacing={.5}>{candidate.email && <Tooltip title={candidate.email}><MailOutlineRoundedIcon fontSize="small" color="action" /></Tooltip>}{candidate.linkedin_url && <Tooltip title="LinkedIn profili var"><LinkedInIcon fontSize="small" color="primary" /></Tooltip>}{!candidate.email && !candidate.linkedin_url && <Typography variant="caption" color="text.secondary">—</Typography>}</Stack></TableCell>
          <TableCell align="right" onClick={(event) => event.stopPropagation()}><Stack direction="row" spacing={.5} justifyContent="flex-end">
            {candidate.workflow_status === 'YENİ' && <Tooltip title="Kısa listeye al"><Button size="small" startIcon={<StarBorderRoundedIcon />} onClick={() => action.mutate({ kind: 'shortlist', candidate })}>Seç</Button></Tooltip>}
            {candidate.workflow_status === 'KISA LİSTE' && <><Button size="small" color="warning" startIcon={<StarRoundedIcon />} onClick={() => action.mutate({ kind: 'unshortlist', candidate })}>Çıkar</Button><Button size="small" startIcon={<AutoAwesomeRoundedIcon />} onClick={() => action.mutate({ kind: 'enrich', candidate })}>E-posta bul</Button></>}
            {['ENRICH EDİLDİ', 'MANUEL İNCELEME'].includes(candidate.workflow_status) && candidate.email && <Button size="small" variant="outlined" onClick={() => openDraft(candidate)}>Taslak</Button>}
            <Button size="small" endIcon={<ArrowForwardRoundedIcon />} onClick={() => setSelected(candidate)}>Detay</Button>
          </Stack></TableCell>
        </TableRow>)}</TableBody>
      </Table>{!rows.length && <EmptyBlock title="Filtreye uygun aday yok" description="Arama ölçütlerini değiştirin veya kampanya ekranından yeni aday keşfi başlatın." />}</TableContainer></Card>}

    <CandidateDrawer candidate={selected} onClose={() => setSelected(undefined)} />
    <Dialog open={Boolean(draftCandidate)} onClose={() => setDraftCandidate(undefined)} fullWidth maxWidth="xs"><DialogTitle>İletişim taslağı oluştur</DialogTitle><DialogContent dividers><Typography color="text.secondary" sx={{ mb: 2 }}>{draftCandidate?.first_name} {draftCandidate?.last_name} için kanal ve mesaj türünü seçin.</Typography><Stack spacing={2}><TextField select label="Kanal" value={channel} onChange={(e) => setChannel(e.target.value as Channel)}><MenuItem value="E-POSTA" disabled={!draftCandidate?.email}>E-posta</MenuItem></TextField><TextField select label="Mesaj türü" value={messageType} onChange={(e) => setMessageType(e.target.value as Communication['message_type'])}><MenuItem value="İLK DAVET">İlk davet</MenuItem><MenuItem value="TAKİP 1">Takip 1</MenuItem><MenuItem value="TAKİP 2">Takip 2</MenuItem></TextField></Stack></DialogContent><DialogActions><Button onClick={() => setDraftCandidate(undefined)}>Vazgeç</Button><Button variant="contained" disabled={draft.isPending} onClick={() => draft.mutate()}>{draft.isPending ? 'Hazırlanıyor…' : 'Taslak oluştur'}</Button></DialogActions></Dialog>
    <Snackbar open={Boolean(notice)} autoHideDuration={3500} onClose={() => setNotice('')} message={notice} />
  </>
}
