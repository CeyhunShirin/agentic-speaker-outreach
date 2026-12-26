import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Avatar, Box, Button, Divider, Drawer, IconButton, Link, Stack, TextField, Typography } from '@mui/material'
import CloseRoundedIcon from '@mui/icons-material/CloseRounded'
import LinkedInIcon from '@mui/icons-material/LinkedIn'
import MailOutlineRoundedIcon from '@mui/icons-material/MailOutlineRounded'
import EventNoteRoundedIcon from '@mui/icons-material/EventNoteRounded'
import SaveRoundedIcon from '@mui/icons-material/SaveRounded'
import { api } from '../api/client'
import type { Candidate, ReplyStatus } from '../types'
import { StatusChip } from './StatusChip'
import { EmptyBlock } from './Feedback'
import { formatDate, initials } from '../utils'

export function CandidateDrawer({ candidate, onClose }: { candidate?: Candidate; onClose: () => void }) {
  const queryClient = useQueryClient()
  const [notes, setNotes] = useState('')
  useEffect(() => setNotes(candidate?.notes ?? ''), [candidate])
  const communications = useQuery({
    queryKey: ['communications', candidate?.candidate_id],
    queryFn: () => api.communications({ candidate_id: candidate!.candidate_id }),
    enabled: Boolean(candidate),
  })
  const save = useMutation({
    mutationFn: () => api.updateCandidate(candidate!.candidate_id, { notes }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['candidates'] }),
  })
  const resolve = useMutation({
    mutationFn: (response_status: ReplyStatus) => api.updateCandidate(candidate!.candidate_id, { response_status }),
    onSuccess: () => {
      void queryClient.invalidateQueries()
      onClose()
    },
  })

  return <Drawer anchor="right" open={Boolean(candidate)} onClose={onClose} PaperProps={{ sx: { width: { xs: '100%', sm: 520 }, p: 0 } }}>
    {candidate && <>
      <Box sx={{ p: 3, pb: 2.5, bgcolor: '#111C44', color: '#fff' }}>
        <Box sx={{ display: 'flex', justifyContent: 'flex-end' }}><IconButton onClick={onClose} sx={{ color: '#fff' }}><CloseRoundedIcon /></IconButton></Box>
        <Box sx={{ display: 'flex', gap: 2, alignItems: 'center' }}><Avatar sx={{ width: 58, height: 58, bgcolor: 'secondary.main', fontWeight: 800, fontSize: 19 }}>{initials(candidate.first_name, candidate.last_name)}</Avatar><Box><Typography variant="h2" color="inherit">{candidate.first_name} {candidate.last_name}</Typography><Typography sx={{ color: '#AFB8D1' }}>{candidate.title} · {candidate.organization}</Typography></Box></Box>
        <Stack direction="row" gap={1} flexWrap="wrap" sx={{ mt: 2.3 }}><StatusChip value={candidate.workflow_status} /><StatusChip value={candidate.response_status} /></Stack>
      </Box>
      <Box className="scrollbar" sx={{ p: 3, overflowY: 'auto' }}>
        <Typography variant="overline" color="text.secondary" fontWeight={800}>PROFİL</Typography>
        <Box sx={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 2, mt: 1.2 }}>
          <Box><Typography variant="caption" color="text.secondary">Uzmanlık alanı</Typography><Typography fontWeight={700}>{candidate.area || '—'}</Typography></Box>
          <Box><Typography variant="caption" color="text.secondary">Konum</Typography><Typography fontWeight={700}>{candidate.location || '—'}</Typography></Box>
          <Box><Typography variant="caption" color="text.secondary">Uygunluk puanı</Typography><Typography fontWeight={800} color="primary.main">{candidate.fit_score ?? 0}/100</Typography></Box>
          <Box><Typography variant="caption" color="text.secondary">Sonraki takip</Typography><Typography fontWeight={700}>{formatDate(candidate.next_followup_at)}</Typography></Box>
        </Box>
        {candidate.fit_reason && <Box sx={{ mt: 2, p: 1.6, bgcolor: '#F6F7FB', borderRadius: 2 }}><Typography variant="caption" color="text.secondary">Uygunluk gerekçesi</Typography><Typography variant="body2" sx={{ mt: .4 }}>{candidate.fit_reason}</Typography></Box>}
        <Stack direction="row" spacing={1} sx={{ mt: 2 }}>
          {candidate.email && <Button component={Link} href={`mailto:${candidate.email}`} startIcon={<MailOutlineRoundedIcon />} variant="outlined">E-posta</Button>}
          {candidate.linkedin_url && <Button component={Link} href={candidate.linkedin_url} target="_blank" rel="noopener" startIcon={<LinkedInIcon />} variant="outlined">LinkedIn</Button>}
        </Stack>
        <Divider sx={{ my: 3 }} />
        <Typography variant="overline" color="text.secondary" fontWeight={800}>İLETİŞİM ZAMAN ÇİZELGESİ</Typography>
        <Stack spacing={2} sx={{ mt: 1.5 }}>
          {communications.data?.length ? communications.data.map((item) => <Box key={item.communication_id} sx={{ display: 'grid', gridTemplateColumns: '12px 1fr', gap: 1.5 }}>
            <Box sx={{ display: 'flex', justifyContent: 'center' }}><Box sx={{ width: 9, height: 9, mt: .8, borderRadius: '50%', bgcolor: item.direction === 'GELEN' ? 'success.main' : 'primary.main', boxShadow: '0 0 0 4px #EEF0FF' }} /></Box>
            <Box sx={{ pb: 1.5, borderBottom: '1px solid #EEF0F5' }}><Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 1 }}><Typography fontWeight={750}>{item.message_type} · {item.channel}</Typography><Typography variant="caption" color="text.secondary">{formatDate(item.sent_at ?? item.received_at ?? item.drafted_at, true)}</Typography></Box><Typography variant="body2" color="text.secondary" sx={{ mt: .4, display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>{item.content}</Typography></Box>
          </Box>) : <EmptyBlock title="İletişim geçmişi yok" description="İlk taslak hazırlandığında burada görünecek." />}
        </Stack>
        {candidate.manual_review && <Box sx={{ mt: 2.5, p: 2, borderRadius: 2.5, bgcolor: '#FFF7E4', border: '1px solid #F4D995' }}>
          <Typography fontWeight={800}>Manuel karar gerekli</Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mt: .4 }}>Belirsiz yanıtı inceleyip adayın durumunu seçin.</Typography>
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1} sx={{ mt: 1.5 }}>
            <Button color="success" variant="contained" disabled={resolve.isPending} onClick={() => resolve.mutate('OLUMLU')}>Olumlu</Button>
            <Button color="error" variant="outlined" disabled={resolve.isPending} onClick={() => resolve.mutate('OLUMSUZ')}>Olumsuz</Button>
            <Button variant="outlined" disabled={resolve.isPending} onClick={() => resolve.mutate('CEVAP BEKLENİYOR')}>Cevap bekleniyor</Button>
          </Stack>
        </Box>}
        <Divider sx={{ my: 3 }} />
        <Typography variant="overline" color="text.secondary" fontWeight={800}>NOTLAR</Typography>
        <TextField fullWidth multiline minRows={3} sx={{ mt: 1 }} placeholder="Bu adayla ilgili ekip notları…" value={notes} onChange={(e) => setNotes(e.target.value)} />
        <Button variant="contained" startIcon={<SaveRoundedIcon />} sx={{ mt: 1.2 }} disabled={save.isPending || notes === (candidate.notes ?? '')} onClick={() => save.mutate()}>{save.isPending ? 'Kaydediliyor…' : 'Notu kaydet'}</Button>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: .8, mt: 3, color: 'text.secondary' }}><EventNoteRoundedIcon fontSize="small" /><Typography variant="caption">Son iletişim: {formatDate(candidate.last_contact_at, true)}</Typography></Box>
      </Box>
    </>}
  </Drawer>
}
