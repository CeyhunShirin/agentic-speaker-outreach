import { useQuery } from '@tanstack/react-query'
import { alpha } from '@mui/material/styles'
import { Box, Button, Card, CardContent, Chip, LinearProgress, Stack, Typography } from '@mui/material'
import Groups2RoundedIcon from '@mui/icons-material/Groups2Rounded'
import StarRoundedIcon from '@mui/icons-material/StarRounded'
import HourglassTopRoundedIcon from '@mui/icons-material/HourglassTopRounded'
import ThumbUpAltRoundedIcon from '@mui/icons-material/ThumbUpAltRounded'
import ArrowForwardRoundedIcon from '@mui/icons-material/ArrowForwardRounded'
import WarningAmberRoundedIcon from '@mui/icons-material/WarningAmberRounded'
import { Bar, BarChart, CartesianGrid, Cell, Legend, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Link } from 'react-router-dom'
import { api } from '../api/client'
import { PageHeader } from '../components/PageHeader'
import { ErrorBlock, LoadingBlock } from '../components/Feedback'
import { palette } from '../theme'
import { formatDate } from '../utils'

const chartColors = [palette.blue, palette.mint, palette.amber, palette.coral, '#8B5CF6', '#64748B']

function MetricCard({ title, value, helper, icon, color }: { title: string; value: number; helper: string; icon: React.ReactNode; color: string }) {
  return <Card><CardContent sx={{ p: '20px !important' }}>
    <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
      <Box><Typography color="text.secondary" variant="body2" fontWeight={650}>{title}</Typography><Typography sx={{ fontSize: 31, fontWeight: 800, letterSpacing: '-.04em', mt: .7 }}>{value.toLocaleString('tr-TR')}</Typography></Box>
      <Box sx={{ width: 42, height: 42, display: 'grid', placeItems: 'center', color, bgcolor: alpha(color, .12), borderRadius: 3 }}>{icon}</Box>
    </Box>
    <Typography variant="caption" color="text.secondary">{helper}</Typography>
  </CardContent></Card>
}

export function OverviewPage() {
  const summary = useQuery({ queryKey: ['dashboard'], queryFn: api.dashboard })
  const activity = useQuery({ queryKey: ['activity'], queryFn: () => api.activity(12) })
  if (summary.isLoading) return <><PageHeader eyebrow="OPERASYON MERKEZİ" title="Genel Bakış" description="Konuşmacı davet sürecinin anlık görünümü." /><LoadingBlock /></>
  if (summary.isError || !summary.data) return <><PageHeader eyebrow="OPERASYON MERKEZİ" title="Genel Bakış" description="Konuşmacı davet sürecinin anlık görünümü." /><ErrorBlock error={summary.error} retry={() => void summary.refetch()} /></>

  const data = summary.data
  const areaData = Object.entries(data.by_area ?? {}).map(([ad, deger]) => ({ ad, deger })).sort((a, b) => b.deger - a.deger).slice(0, 8)
  const flowData = Object.entries(data.by_workflow ?? {}).map(([ad, deger]) => ({ ad, deger }))
  const replyData = [
    { ad: 'Olumlu', deger: data.positive }, { ad: 'Olumsuz', deger: data.negative }, { ad: 'Bekleniyor', deger: data.waiting_reply },
  ].filter((item) => item.deger > 0)
  const conversion = data.total_candidates ? Math.round((data.positive / data.total_candidates) * 100) : 0

  return <>
    <PageHeader eyebrow="OPERASYON MERKEZİ" title="Genel Bakış" description="Konuşmacı davet sürecinin anlık görünümü." actions={<Button component={Link} to="/adaylar" variant="contained" endIcon={<ArrowForwardRoundedIcon />}>Adayları gör</Button>} />
    <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: 'repeat(2,1fr)', xl: 'repeat(4,1fr)' }, gap: 2 }}>
      <MetricCard title="Toplam aday" value={data.total_candidates} helper="Apollo ve manuel kayıtlar" icon={<Groups2RoundedIcon />} color={palette.blue} />
      <MetricCard title="Kısa liste" value={data.shortlisted} helper="İletişime uygun adaylar" icon={<StarRoundedIcon />} color="#8B5CF6" />
      <MetricCard title="Onay bekliyor" value={data.awaiting_approval} helper="İncelenecek mesaj taslağı" icon={<HourglassTopRoundedIcon />} color={palette.amber} />
      <MetricCard title="Olumlu yanıt" value={data.positive} helper={`Toplam adayda %${conversion} dönüşüm`} icon={<ThumbUpAltRoundedIcon />} color={palette.mint} />
    </Box>

    <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', xl: 'minmax(0,1.5fr) minmax(330px,.8fr)' }, gap: 2, mt: 2 }}>
      <Card><CardContent sx={{ p: 2.5 }}>
        <Box sx={{ mb: 2 }}><Typography variant="h3">Uzmanlık alanlarına göre adaylar</Typography><Typography variant="body2" color="text.secondary">Kapsama dengesi ve yoğunluk</Typography></Box>
        {areaData.length ? <Box sx={{ height: 310 }}><ResponsiveContainer width="100%" height="100%"><BarChart data={areaData} margin={{ top: 8, right: 8, bottom: 8, left: -16 }}>
          <CartesianGrid stroke="#EDF0F5" vertical={false} /><XAxis dataKey="ad" tick={{ fontSize: 12, fill: '#68738D' }} axisLine={false} tickLine={false} /><YAxis allowDecimals={false} tick={{ fontSize: 12, fill: '#68738D' }} axisLine={false} tickLine={false} /><Tooltip cursor={{ fill: '#F6F7FB' }} /><Bar dataKey="deger" name="Aday" fill={palette.blue} radius={[7, 7, 0, 0]} maxBarSize={46} /></BarChart></ResponsiveContainer></Box> : <Box sx={{ height: 310, display: 'grid', placeItems: 'center', color: 'text.secondary' }}>Alan dağılımı için aday ekleyin.</Box>}
      </CardContent></Card>
      <Card><CardContent sx={{ p: 2.5 }}>
        <Typography variant="h3">Yanıt dağılımı</Typography><Typography variant="body2" color="text.secondary">Ulaşılan konuşmacıların durumu</Typography>
        {replyData.length ? <Box sx={{ height: 235, mt: 1 }}><ResponsiveContainer width="100%" height="100%"><PieChart><Pie data={replyData} dataKey="deger" nameKey="ad" innerRadius={58} outerRadius={88} paddingAngle={4}>{replyData.map((_, i) => <Cell key={i} fill={[palette.mint, palette.coral, palette.amber][i]} />)}</Pie><Tooltip /><Legend iconType="circle" /></PieChart></ResponsiveContainer></Box> : <Box sx={{ height: 235, display: 'grid', placeItems: 'center', color: 'text.secondary' }}>Henüz yanıt verisi yok.</Box>}
        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', p: 1.5, borderRadius: 2.5, bgcolor: alpha(palette.blue, .06) }}><Typography variant="body2" fontWeight={700}>Olumlu dönüşüm</Typography><Chip size="small" color="success" label={`%${conversion}`} /></Box>
      </CardContent></Card>
    </Box>

    <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', lg: 'minmax(0,1.5fr) minmax(300px,.8fr)' }, gap: 2, mt: 2 }}>
      <Card><CardContent sx={{ p: 2.5 }}>
        <Typography variant="h3">Operasyon hunisi</Typography><Typography variant="body2" color="text.secondary" sx={{ mb: 2.5 }}>Adayların mevcut akış aşaması</Typography>
        <Stack spacing={1.8}>{flowData.length ? flowData.map((item, index) => <Box key={item.ad}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', mb: .65 }}><Typography variant="body2" fontWeight={700}>{item.ad}</Typography><Typography variant="body2" color="text.secondary">{item.deger}</Typography></Box>
          <LinearProgress variant="determinate" value={data.total_candidates ? (item.deger / data.total_candidates) * 100 : 0} sx={{ height: 7, borderRadius: 8, bgcolor: '#EEF0F6', '& .MuiLinearProgress-bar': { borderRadius: 8, bgcolor: chartColors[index % chartColors.length] } }} />
        </Box>) : <Typography color="text.secondary">Henüz akış verisi yok.</Typography>}</Stack>
      </CardContent></Card>
      <Card><CardContent sx={{ p: 2.5 }}>
        <Typography variant="h3">Bugünün odağı</Typography><Typography variant="body2" color="text.secondary" sx={{ mb: 2.3 }}>Aksiyon gerektiren kayıtlar</Typography>
        <Stack spacing={1.5}>
          <Box sx={{ p: 1.7, border: '1px solid #F3E2B7', bgcolor: '#FFFBF0', borderRadius: 2.5, display: 'flex', gap: 1.3 }}><HourglassTopRoundedIcon color="warning" /><Box><Typography fontWeight={750}>{data.awaiting_approval} taslak onay bekliyor</Typography><Typography variant="body2" color="text.secondary">Gönderilmeden önce inceleyin.</Typography></Box></Box>
          <Box sx={{ p: 1.7, border: '1px solid #E4E7EF', borderRadius: 2.5, display: 'flex', gap: 1.3 }}><WarningAmberRoundedIcon color="secondary" /><Box><Typography fontWeight={750}>{data.manual_review} manuel inceleme</Typography><Typography variant="body2" color="text.secondary">Düşük güvenli yanıtları kontrol edin.</Typography></Box></Box>
          <Box sx={{ p: 1.7, border: '1px solid #E4E7EF', borderRadius: 2.5 }}><Typography fontWeight={750}>{data.due_followups} takip zamanı geldi</Typography><Typography variant="body2" color="text.secondary">Takip taslaklarını hazırlayın.</Typography></Box>
        </Stack>
      </CardContent></Card>
    </Box>

    <Card sx={{ mt: 2 }}><CardContent sx={{ p: 2.5 }}>
      <Typography variant="h3">Son aktiviteler</Typography><Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>Taslak, gönderim ve yanıt hareketleri; mesaj içeriği gösterilmez.</Typography>
      <Stack spacing={1}>{activity.data?.length ? activity.data.map((item) => <Box key={item.activity_id} sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: 'minmax(180px,.8fr) minmax(220px,1fr) 140px 180px' }, gap: 1, py: 1.1, borderBottom: '1px solid #EEF0F5', alignItems: 'center' }}><Typography fontWeight={750}>{item.candidate_name}</Typography><Typography variant="body2">{item.event}</Typography><Chip size="small" variant="outlined" label={item.channel} sx={{ justifySelf: { md: 'start' } }} /><Typography variant="caption" color="text.secondary">{formatDate(item.occurred_at, true)} · {item.status}</Typography></Box>) : <Typography color="text.secondary">Henüz iletişim aktivitesi yok.</Typography>}</Stack>
    </CardContent></Card>
  </>
}
