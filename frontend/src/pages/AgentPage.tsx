import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Alert, Box, Button, Card, CardContent, Chip, CircularProgress, Divider, Stack, TextField, Typography } from '@mui/material'
import AutoAwesomeRoundedIcon from '@mui/icons-material/AutoAwesomeRounded'
import PlayArrowRoundedIcon from '@mui/icons-material/PlayArrowRounded'
import RestartAltRoundedIcon from '@mui/icons-material/RestartAltRounded'
import PeopleAltRoundedIcon from '@mui/icons-material/PeopleAltRounded'
import { api } from '../api/client'
import type { AgentSearchPlan } from '../types'
import { PageHeader } from '../components/PageHeader'

const COMMAND_STORAGE_KEY = 'aisummit.agent-command'

export function AgentPage() {
  const queryClient = useQueryClient()
  const [command, setCommand] = useState(() => localStorage.getItem(COMMAND_STORAGE_KEY) ?? '')
  const [plan, setPlan] = useState<AgentSearchPlan>()
  const [executionMessage, setExecutionMessage] = useState('')

  const updateCommand = (value: string) => {
    setCommand(value)
    localStorage.setItem(COMMAND_STORAGE_KEY, value)
    setPlan(undefined)
    setExecutionMessage('')
  }

  const planner = useMutation({
    mutationFn: () => api.planAgentCommand(command),
    onSuccess: (nextPlan) => {
      setPlan(nextPlan)
      setExecutionMessage('')
    },
  })
  const executor = useMutation({
    mutationFn: () => api.executeAgentPlan(plan!),
    onSuccess: (result) => {
      void queryClient.invalidateQueries()
      window.location.assign(`/adaylar?job=${encodeURIComponent(result.job.job_id ?? '')}`)
    },
  })

  return <>
    <PageHeader eyebrow="DOĞAL DİL AGENTİ" title="Agent Komuta Merkezi" description="Kendi görevinizi yazın; AI bir arama planı oluştursun. İşlem yalnızca siz onayladıktan sonra başlar." />
    <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', lg: 'minmax(0,1.1fr) minmax(380px,.9fr)' }, gap: 2 }}>
      <Card><CardContent sx={{ p: { xs: 2.2, md: 3 } }}>
        <Typography variant="h3">Modele görev ver</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: .6 }}>Yalnızca yapmak istediğiniz görevi yazın. Komutunuz çalıştırıldıktan ve sayfa yenilendikten sonra da burada kalır.</Typography>
        <TextField fullWidth multiline minRows={7} value={command} onChange={(event) => updateCommand(event.target.value)} placeholder="Yapılmasını istediğiniz görevi yazın…" sx={{ mt: 2 }} />
        <Button variant="contained" size="large" startIcon={planner.isPending ? <CircularProgress color="inherit" size={18} /> : <AutoAwesomeRoundedIcon />} disabled={command.trim().length < 5 || planner.isPending} onClick={() => planner.mutate()} sx={{ mt: 2.5 }}>{planner.isPending ? 'Model planlıyor…' : 'Plan oluştur'}</Button>
        {planner.isError && <Alert severity="error" sx={{ mt: 2 }}>{planner.error.message}</Alert>}
        {executionMessage && <Alert severity="success" sx={{ mt: 2 }} action={<Button color="inherit" size="small" href="/adaylar" startIcon={<PeopleAltRoundedIcon />}>Adayları gör</Button>}>{executionMessage}</Alert>}
      </CardContent></Card>

      <Card><CardContent sx={{ p: { xs: 2.2, md: 3 } }}>
        <Typography variant="h3">Çalıştırma planı</Typography>
        {!plan ? <Alert severity="info" sx={{ mt: 2 }}>Görevinizi yazıp “Plan oluştur” dediğinizde modelin yapacağı işlemler burada gösterilecek.</Alert> : <Stack spacing={2} sx={{ mt: 2 }}>
          <Box><Typography variant="overline" color="text.secondary">Kampanya</Typography><Typography fontWeight={800}>{plan.campaign_name}</Typography></Box>
          {plan.target_names.length > 0 && <Box><Typography variant="overline" color="text.secondary">Aranan kişiler</Typography><Stack direction="row" useFlexGap flexWrap="wrap" gap={.7}>{plan.target_names.map((item) => <Chip key={item} label={item} color="secondary" variant="outlined" />)}</Stack></Box>}
          <Box><Typography variant="overline" color="text.secondary">Hedef alanlar</Typography><Stack direction="row" useFlexGap flexWrap="wrap" gap={.7}>{plan.target_areas.map((item) => <Chip key={item} label={item} color="primary" variant="outlined" />)}</Stack></Box>
          <Box><Typography variant="overline" color="text.secondary">Unvanlar</Typography><Stack direction="row" useFlexGap flexWrap="wrap" gap={.7}>{plan.target_titles.map((item) => <Chip key={item} label={item} variant="outlined" />)}</Stack></Box>
          <Box><Typography variant="overline" color="text.secondary">Konum, sayı ve uyum</Typography><Typography>{plan.target_locations.join(', ')} · En fazla {plan.max_results} aday{plan.minimum_fit_score > 0 ? ` · En az %${plan.minimum_fit_score} uyum` : ''}</Typography></Box>
          <Alert severity="success">{plan.explanation}</Alert>
          <Divider />
          <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1}>
            <Button variant="contained" color="success" startIcon={executor.isPending ? <CircularProgress color="inherit" size={18} /> : <PlayArrowRoundedIcon />} disabled={executor.isPending || Boolean(executionMessage)} onClick={() => executor.mutate()}>{executor.isPending ? 'Görev başlatılıyor…' : executionMessage ? 'Görev başlatıldı' : 'Planı onayla ve çalıştır'}</Button>
            <Button startIcon={<RestartAltRoundedIcon />} disabled={executor.isPending} onClick={() => { setPlan(undefined); setExecutionMessage('') }}>Planı değiştir</Button>
          </Stack>
          {executor.isError && <Alert severity="error">{executor.error.message}</Alert>}
        </Stack>}
      </CardContent></Card>
    </Box>
  </>
}
