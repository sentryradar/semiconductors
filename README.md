# semiconductors

SENTRYRADAR 반도체(Semiconductors) 뉴스 브리핑 저장소입니다.

- GitHub Pages: https://sentryradar.github.io/semiconductors/
- 브랜치 계층: `main` ← `develop` ← 작업 브랜치(`feat/*`, `fix/*`, `docs/*`, `chore/*`)
- 정기 트리거 슬롯: `7 * * * *` (Cloudflare Worker `sentryradar-cron-dispatcher`)

## 확정 필터 (옵션 B, 17개 기업)

- 팹리스 및 설계/IP: `Nvidia`, `AMD`, `Broadcom`, `Qualcomm`, `Arm`
- 파운드리 및 IDM: `TSMC`, `Intel`, `삼성전자`, `SMIC`
- 메모리: `SK하이닉스`, `Micron`, `CXMT`
- 아날로그: `Texas Instruments`
- 장비: `ASML`, `Applied Materials`, `Lam Research`, `Tokyo Electron`

## Phase 상태

- Phase 1: 저장소 부트스트랩, GitHub Pages, Actions 기본 골격, Cloudflare Worker 크론 슬롯 확장
- Phase 2: 수집·선별·요약 스크립트 및 전용 UI 연결 예정
