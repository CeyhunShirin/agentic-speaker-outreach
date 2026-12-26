import { useMutation, useQuery } from '@tanstack/react-query'
import { Alert, Box, Button, Card, CardContent, CircularProgress, Divider, Stack, Typography } from '@mui/material'
import DownloadRoundedIcon from '@mui/icons-material/DownloadRounded'
import StorageRoundedIcon from '@mui/icons-material/StorageRounded'
import CloudDoneRoundedIcon from '@mui/icons-material/CloudDoneRounded'
import SecurityRoundedIcon from '@mui/icons-material/SecurityRounded'
import { api } from '../api/client'
import { PageHeader } from '../components/PageHeader'
import { ErrorBlock, LoadingBlock } from '../components/Feedback'
import { StatusChip } from '../components/StatusChip'
import { downloadBlob, formatDate } from '../utils'

export function IntegrationsPage() {
  const health = useQuery({ queryKey: ['health'], queryFn: api.integrations })
  const oauth = useQuery({ queryKey: ['email-oauth'], queryFn: api.outlookOAuthStatus })
  const issues = useQuery({ queryKey: ['issues'], queryFn: () => api.issues(50) })
  const excel = useMutation({ mutationFn: api.downloadExcel, onSuccess: (blob) => downloadBlob(blob, `aisummit_konusmacilar_${new Date().toISOString().slice(0, 10)}.xlsx`) })
  const operation = useMutation({
    mutationFn: (kind: 'sync' | 'followups') => kind === 'sync' ? api.syncOutlook() : api.runFollowups(),
    onSuccess: () => void health.refetch(),
  })
  const mailName = oauth.data?.provider === 'gmail' ? 'Gmail' : 'Outlook'
  return <>
    <PageHeader eyebrow="SİSTEM DURUMU" title="Entegrasyonlar" description="Veri deposu, yapay zekâ ve iletişim servislerinin bağlantı durumunu izleyin." actions={<Button variant="contained" startIcon={excel.isPending ? <CircularProgress color="inherit" size={16} /> : <DownloadRoundedIcon />} disabled={excel.isPending} onClick={() => excel.mutate()}>Excel’i indir</Button>} />
    <Card sx={{ mb: 2 }}><CardContent sx={{ p: 2 }}>
      {oauth.data?.mode === 'delegated' && <Alert severity={oauth.data.connected ? 'success' : oauth.data.authorization_ready ? 'info' : 'warning'} sx={{ mb: 1.5 }} action={!oauth.data.connected && oauth.data.start_url ? <Button color="inherit" size="small" onClick={() => window.location.assign(oauth.data!.start_url!)}>{mailName} hesabını bağla</Button> : undefined}>{oauth.data.connected ? `${mailName} hesabı bağlı; yenileme tokenı güvenli sunucu deposunda.` : oauth.data.authorization_ready ? `${mailName} hesabını bağlayarak gönderme ve cevap okuma izinlerini onaylayın.` : `${mailName} OAuth istemci ve redirect URI ayarlarını tamamlayın.`}</Alert>}
      <Stack direction={{ xs: 'column', md: 'row' }} spacing={1}><Button variant="outlined" disabled={operation.isPending} onClick={() => operation.mutate('sync')}>{mailName} kutusunu şimdi eşitle</Button><Button variant="outlined" disabled={operation.isPending} onClick={() => operation.mutate('followups')}>Takipleri şimdi hazırla</Button>{operation.isPending && <CircularProgress size={22} sx={{ alignSelf: 'center' }} />}</Stack>{operation.isSuccess && <Alert severity="success" sx={{ mt: 1.5 }}>İşlem kuyruğa alındı.</Alert>}{operation.isError && <Alert severity="error" sx={{ mt: 1.5 }}>{operation.error.message}</Alert>}
    </CardContent></Card>
    {health.isLoading ? <LoadingBlock /> : health.isError ? <ErrorBlock error={health.error} retry={() => void health.refetch()} /> : <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: 'repeat(2,minmax(0,1fr))' }, gap: 2 }}>
      {health.data?.map((item) => <Card key={item.name}><CardContent sx={{ p: 2.5 }}><Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 2 }}><Box sx={{ display: 'flex', gap: 1.4 }}><Box sx={{ width: 42, height: 42, borderRadius: 2.5, bgcolor: item.status === 'healthy' ? '#E8F8F4' : '#FFF7E4', color: item.status === 'healthy' ? 'success.main' : 'warning.main', display: 'grid', placeItems: 'center' }}><CloudDoneRoundedIcon /></Box><Box><Typography variant="h3">{item.name}</Typography><Typography variant="body2" color="text.secondary" sx={{ mt: .4 }}>{item.description}</Typography></Box></Box><StatusChip value={item.status} /></Box>{item.checked_at && <><Divider sx={{ my: 1.8 }} /><Typography variant="caption" color="text.secondary">Son kontrol: {formatDate(item.checked_at, true)}</Typography></>}</CardContent></Card>)}
    </Box>}
    <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', lg: '1fr 1fr' }, gap: 2, mt: 2 }}>
      <Card><CardContent sx={{ p: 2.5 }}><Box sx={{ display: 'flex', gap: 1.2, alignItems: 'center' }}><StorageRoundedIcon color="primary" /><Typography variant="h3">Excel ana veri kaynağı</Typography></Box><Typography color="text.secondary" sx={{ mt: 1.2 }}>Adaylar, kampanyalar ve tüm iletişim geçmişi sunucudaki sürümlü Excel dosyasında tutulur. İndirdiğiniz dosya o anki güncel durumu içerir.</Typography>{excel.isError && <Alert severity="error" sx={{ mt: 2 }}>{excel.error.message}</Alert>}</CardContent></Card>
      <Card><CardContent sx={{ p: 2.5 }}><Box sx={{ display: 'flex', gap: 1.2, alignItems: 'center' }}><SecurityRoundedIcon color="success" /><Typography variant="h3">Güvenli operasyon</Typography></Box><Stack spacing={.8} sx={{ mt: 1.2, color: 'text.secondary' }}><Typography variant="body2">• Mesajlar insan onayı olmadan gönderilmez.</Typography><Typography variant="body2">• LinkedIn iletişimi tamamen manuel yürütülür.</Typography><Typography variant="body2">• API anahtarları ve mesaj gövdeleri loglara yazılmaz.</Typography></Stack></CardContent></Card>
    </Box>
    <Card sx={{ mt: 2 }}><CardContent sx={{ p: 2.5 }}><Typography variant="h3">Hatalar ve manuel inceleme</Typography><Typography variant="body2" color="text.secondary" sx={{ mt: .5, mb: 1.5 }}>Eşleşmeyen {mailName} cevapları ve operatör kararı bekleyen adaylar.</Typography>{issues.isLoading ? <LoadingBlock /> : issues.isError ? <ErrorBlock error={issues.error} retry={() => void issues.refetch()} /> : issues.data?.length ? <Stack spacing={1}>{issues.data.map((item) => <Alert key={item.issue_id} severity={item.kind === 'ADAY_HATASI' ? 'error' : 'warning'}><Typography fontWeight={750}>{item.title}</Typography><Typography variant="body2">{item.description}</Typography>{item.occurred_at && <Typography variant="caption">{formatDate(item.occurred_at, true)}</Typography>}</Alert>)}</Stack> : <Alert severity="success">Açık hata veya manuel inceleme kaydı yok.</Alert>}</CardContent></Card>
  </>
}
