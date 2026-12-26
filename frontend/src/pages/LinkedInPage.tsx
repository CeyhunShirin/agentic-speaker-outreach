import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Avatar, Box, Button, Card, CardContent, Chip, Dialog, DialogActions, DialogContent, DialogTitle, FormControl, InputLabel, Link, MenuItem, Select, Snackbar, Stack, TextField, Typography } from '@mui/material'
import LinkedInIcon from '@mui/icons-material/LinkedIn'
import ContentCopyRoundedIcon from '@mui/icons-material/ContentCopyRounded'
import OpenInNewRoundedIcon from '@mui/icons-material/OpenInNewRounded'
import CheckRoundedIcon from '@mui/icons-material/CheckRounded'
import ChatBubbleOutlineRoundedIcon from '@mui/icons-material/ChatBubbleOutlineRounded'
import AutoAwesomeRoundedIcon from '@mui/icons-material/AutoAwesomeRounded'
import { api } from '../api/client'
import type { Candidate, Communication } from '../types'
import { PageHeader } from '../components/PageHeader'
import { EmptyBlock, ErrorBlock, LoadingBlock } from '../components/Feedback'
import { StatusChip } from '../components/StatusChip'
import { initials } from '../utils'

export function LinkedInPage() {
  const queryClient = useQueryClient()
  const candidates = useQuery({ queryKey: ['candidates', 'linkedin'], queryFn: () => api.candidates() })
  const communications = useQuery({ queryKey: ['communications', 'linkedin'], queryFn: () => api.communications() })
  const eligible = useMemo(() => (candidates.data?.items ?? []).filter((candidate) => candidate.linkedin_url), [candidates.data])
  const [candidateId, setCandidateId] = useState('')
  const [content, setContent] = useState('')
  const [replyOpen, setReplyOpen] = useState(false)
  const [reply, setReply] = useState('')
  const [notice, setNotice] = useState('')
  const selected = eligible.find((candidate) => candidate.candidate_id === candidateId)
  const linkedInMessages = (communications.data ?? []).filter((item) => item.channel === 'LINKEDIN')
  const latestDraft = [...linkedInMessages].reverse().find((item) => item.candidate_id === candidateId && ['TASLAK', 'ONAY BEKLİYOR', 'ONAYLANDI'].includes(item.approval_status ?? ''))
  useEffect(() => { if (!candidateId && eligible[0]) setCandidateId(eligible[0].candidate_id) }, [candidateId, eligible])
  useEffect(() => setContent(latestDraft?.content ?? ''), [latestDraft])

  const createDraft = useMutation({ mutationFn: () => api.createDraft(candidateId, { channel: 'LINKEDIN', message_type: 'İLK DAVET' }), onSuccess: () => { setNotice('LinkedIn taslağı hazırlanıyor; tamamlandığında çalışma alanına gelecek.'); void queryClient.invalidateQueries({ queryKey: ['communications'] }) } })
  const markSent = useMutation({ mutationFn: () => api.markLinkedInSent(candidateId, content), onSuccess: () => { setNotice('LinkedIn mesajı gönderildi olarak kaydedildi.'); void queryClient.invalidateQueries() } })
  const saveReply = useMutation({ mutationFn: () => api.recordLinkedInReply(candidateId, reply), onSuccess: () => { setReplyOpen(false); setReply(''); setNotice('Yanıt kaydedildi ve sınıflandırıldı.'); void queryClient.invalidateQueries() } })
  const copy = async () => { await navigator.clipboard.writeText(content); setNotice('Mesaj panoya kopyalandı.') }

  return <>
    <PageHeader eyebrow="MANUEL İLETİŞİM" title="LinkedIn Yardımcısı" description="Taslağı hazırlayın, profili açın ve gönderimi güvenle kaydedin." />
    <Alert severity="info" sx={{ mb: 2 }}>LinkedIn mesajları otomatik gönderilmez ve gelen kutusu taranmaz. Bu ekran manuel gönderimi hızlandırır ve kayıt altında tutar.</Alert>
    {candidates.isLoading ? <LoadingBlock /> : candidates.isError ? <ErrorBlock error={candidates.error} retry={() => void candidates.refetch()} /> : !eligible.length ? <Card><EmptyBlock title="LinkedIn profili olan aday yok" description="Apollo keşfi veya aday düzenleme sonrasında LinkedIn URL’si olan kişiler burada görünür." /></Card> :
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', lg: '330px minmax(0,1fr)' }, gap: 2 }}>
        <Card><CardContent sx={{ p: 2.3 }}><Typography variant="h3">Konuşmacı seçin</Typography><FormControl fullWidth sx={{ mt: 2 }}><InputLabel>Aday</InputLabel><Select inputProps={{ 'aria-label': 'Aday' }} value={candidateId} label="Aday" onChange={(e) => setCandidateId(e.target.value)}>{eligible.map((candidate) => <MenuItem key={candidate.candidate_id} value={candidate.candidate_id}>{candidate.first_name} {candidate.last_name}</MenuItem>)}</Select></FormControl>
          {selected && <Box sx={{ mt: 2.2, p: 2, border: '1px solid #E6E9F2', borderRadius: 3 }}><Avatar sx={{ bgcolor: '#0A66C2', mb: 1.3 }}>{initials(selected.first_name, selected.last_name)}</Avatar><Typography fontWeight={800}>{selected.first_name} {selected.last_name}</Typography><Typography variant="body2" color="text.secondary">{selected.title}</Typography><Typography variant="body2" color="text.secondary">{selected.organization}</Typography><Stack direction="row" gap={.7} flexWrap="wrap" sx={{ mt: 1.5 }}><StatusChip value={selected.workflow_status} /><StatusChip value={selected.response_status} /></Stack></Box>}
          <Button fullWidth variant="outlined" startIcon={<AutoAwesomeRoundedIcon />} sx={{ mt: 2 }} disabled={!selected || createDraft.isPending} onClick={() => createDraft.mutate()}>{createDraft.isPending ? 'Hazırlanıyor…' : 'Yeni taslak hazırla'}</Button>
        </CardContent></Card>
        <Card><CardContent sx={{ p: { xs: 2, md: 2.8 } }}><Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 2 }}><LinkedInIcon sx={{ color: '#0A66C2' }} /><Typography variant="h3">Mesaj çalışma alanı</Typography>{latestDraft && <Chip size="small" variant="outlined" label={latestDraft.message_type} />}</Box><TextField fullWidth multiline minRows={12} placeholder="Taslak oluşturun veya mesajınızı buraya yazın…" value={content} onChange={(e) => setContent(e.target.value)} />
          <Box sx={{ display: 'flex', justifyContent: 'space-between', flexDirection: { xs: 'column', md: 'row' }, gap: 1.2, mt: 2 }}><Stack direction="row" spacing={1}><Button startIcon={<ContentCopyRoundedIcon />} disabled={!content} onClick={() => void copy()}>Kopyala</Button><Button component={Link} href={selected?.linkedin_url ?? '#'} target="_blank" rel="noopener" startIcon={<OpenInNewRoundedIcon />} disabled={!selected}>Profili aç</Button></Stack><Stack direction="row" spacing={1}><Button variant="outlined" startIcon={<ChatBubbleOutlineRoundedIcon />} disabled={!selected} onClick={() => setReplyOpen(true)}>Yanıt kaydet</Button><Button variant="contained" color="success" startIcon={<CheckRoundedIcon />} disabled={!selected || !content.trim() || markSent.isPending} onClick={() => markSent.mutate()}>Gönderildi işaretle</Button></Stack></Box>
        </CardContent></Card>
      </Box>}

    <Dialog open={replyOpen} onClose={() => setReplyOpen(false)} fullWidth maxWidth="sm"><DialogTitle>LinkedIn yanıtını kaydet</DialogTitle><DialogContent dividers><TextField fullWidth multiline minRows={6} label="Gelen yanıt" helperText="Yanıt yapay zekâ tarafından sınıflandırılır; belirsiz sonuçlar manuel incelemeye düşer." value={reply} onChange={(e) => setReply(e.target.value)} /></DialogContent><DialogActions><Button onClick={() => setReplyOpen(false)}>Vazgeç</Button><Button variant="contained" disabled={!reply.trim() || saveReply.isPending} onClick={() => saveReply.mutate()}>Yanıtı kaydet</Button></DialogActions></Dialog>
    <Snackbar open={Boolean(notice)} autoHideDuration={3500} onClose={() => setNotice('')} message={notice} />
  </>
}
