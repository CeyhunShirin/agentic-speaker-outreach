import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Avatar, Box, Button, Card, CardContent, Chip, Dialog, DialogActions, DialogContent, DialogTitle, Divider, Snackbar, Stack, TextField, Typography } from '@mui/material'
import CheckRoundedIcon from '@mui/icons-material/CheckRounded'
import CloseRoundedIcon from '@mui/icons-material/CloseRounded'
import EditRoundedIcon from '@mui/icons-material/EditRounded'
import MailOutlineRoundedIcon from '@mui/icons-material/MailOutlineRounded'
import LinkedInIcon from '@mui/icons-material/LinkedIn'
import AutoAwesomeRoundedIcon from '@mui/icons-material/AutoAwesomeRounded'
import { api } from '../api/client'
import type { Communication } from '../types'
import { PageHeader } from '../components/PageHeader'
import { EmptyBlock, ErrorBlock, LoadingBlock } from '../components/Feedback'
import { formatDate, initials } from '../utils'

export function ApprovalsPage() {
  const queryClient = useQueryClient()
  const approvals = useQuery({ queryKey: ['communications', 'approval'], queryFn: () => api.communications({ approval_status: 'ONAY BEKLİYOR' }) })
  const candidates = useQuery({ queryKey: ['candidates', 'approval-map'], queryFn: () => api.candidates() })
  const [editing, setEditing] = useState<Communication>()
  const [subject, setSubject] = useState('')
  const [content, setContent] = useState('')
  const [notice, setNotice] = useState('')
  const candidateMap = useMemo(() => new Map((candidates.data?.items ?? []).map((candidate) => [candidate.candidate_id, candidate])), [candidates.data])
  const rows = (approvals.data ?? []).filter((item) => item.approval_status === 'ONAY BEKLİYOR')

  const decision = useMutation({
    mutationFn: ({ item, kind }: { item: Communication; kind: 'approve' | 'reject' }) => kind === 'approve' ? api.approve(item.communication_id, { subject: item.subject ?? '', content: item.content }) : api.reject(item.communication_id),
    onSuccess: (_, input) => { setNotice(input.kind === 'approve' ? 'Mesaj onaylandı ve gönderim kuyruğuna alındı.' : 'Taslak reddedildi.'); void queryClient.invalidateQueries({ queryKey: ['communications'] }) },
  })
  const save = useMutation({
    mutationFn: () => api.updateCommunication(editing!.communication_id, { subject, content }),
    onSuccess: () => { setEditing(undefined); setNotice('Taslak güncellendi.'); void queryClient.invalidateQueries({ queryKey: ['communications'] }) },
  })
  const edit = (item: Communication) => { setEditing(item); setSubject(item.subject ?? ''); setContent(item.content); }

  return <>
    <PageHeader eyebrow="İNSAN ONAYI" title="Onay Kuyruğu" description="Hiçbir davet siz incelemeden gönderilmez. Metni düzenleyin, onaylayın veya reddedin." />
    <Alert severity="info" icon={<AutoAwesomeRoundedIcon />} sx={{ mb: 2 }}>Taslaklar yapay zekâ ile kişiselleştirildi ve kalite kontrolünden geçirildi. Göndermeden önce isim, kurum ve etkinlik bilgisini doğrulayın.</Alert>
    {approvals.isLoading ? <LoadingBlock /> : approvals.isError ? <ErrorBlock error={approvals.error} retry={() => void approvals.refetch()} /> : !rows.length ? <Card><EmptyBlock title="Onay kuyruğu temiz" description="Yeni taslaklar hazırlandığında burada görünecek." /></Card> :
      <Stack spacing={2}>{rows.map((item) => {
        const candidate = candidateMap.get(item.candidate_id)
        return <Card key={item.communication_id}><CardContent sx={{ p: { xs: 2, md: 2.7 } }}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', flexDirection: { xs: 'column', sm: 'row' }, gap: 2 }}>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.4 }}><Avatar sx={{ bgcolor: item.channel === 'LINKEDIN' ? '#0A66C2' : 'primary.main' }}>{initials(candidate?.first_name, candidate?.last_name)}</Avatar><Box><Typography variant="h3">{candidate ? `${candidate.first_name} ${candidate.last_name}` : `Aday · ${item.candidate_id}`}</Typography><Typography variant="body2" color="text.secondary">{candidate ? `${candidate.title} · ${candidate.organization}` : 'Aday bilgisi yükleniyor'}</Typography></Box></Box>
            <Stack direction="row" spacing={1} alignItems="center"><Chip size="small" icon={item.channel === 'LINKEDIN' ? <LinkedInIcon /> : <MailOutlineRoundedIcon />} label={item.channel} /><Chip size="small" variant="outlined" label={item.message_type} /></Stack>
          </Box>
          <Divider sx={{ my: 2 }} />
          {item.subject && <Typography fontWeight={800} sx={{ mb: 1 }}>{item.subject}</Typography>}
          <Typography sx={{ whiteSpace: 'pre-wrap', lineHeight: 1.7, color: 'text.secondary', maxHeight: 170, overflow: 'auto' }}>{item.content}</Typography>
          <Box sx={{ mt: 2, pt: 2, borderTop: '1px solid #EEF0F5', display: 'flex', justifyContent: 'space-between', alignItems: { xs: 'stretch', md: 'center' }, flexDirection: { xs: 'column', md: 'row' }, gap: 1.5 }}><Typography variant="caption" color="text.secondary">Hazırlandı: {formatDate(item.drafted_at, true)}</Typography><Stack direction="row" spacing={1}><Button startIcon={<EditRoundedIcon />} onClick={() => edit(item)}>Düzenle</Button><Button color="error" variant="outlined" startIcon={<CloseRoundedIcon />} disabled={decision.isPending} onClick={() => decision.mutate({ item, kind: 'reject' })}>Reddet</Button><Button color="success" variant="contained" startIcon={<CheckRoundedIcon />} disabled={decision.isPending} onClick={() => decision.mutate({ item, kind: 'approve' })}>Onayla</Button></Stack></Box>
        </CardContent></Card>
      })}</Stack>}

    <Dialog open={Boolean(editing)} onClose={() => setEditing(undefined)} fullWidth maxWidth="md"><DialogTitle>Taslağı düzenle</DialogTitle><DialogContent dividers><Stack spacing={2}><TextField label="Konu" value={subject} onChange={(e) => setSubject(e.target.value)} disabled={editing?.channel === 'LINKEDIN'} /><TextField label="Mesaj" value={content} onChange={(e) => setContent(e.target.value)} multiline minRows={10} /></Stack></DialogContent><DialogActions><Button onClick={() => setEditing(undefined)}>Vazgeç</Button><Button variant="contained" disabled={save.isPending || !content.trim()} onClick={() => save.mutate()}>{save.isPending ? 'Kaydediliyor…' : 'Değişiklikleri kaydet'}</Button></DialogActions></Dialog>
    <Snackbar open={Boolean(notice)} autoHideDuration={4000} onClose={() => setNotice('')} message={notice} />
  </>
}
