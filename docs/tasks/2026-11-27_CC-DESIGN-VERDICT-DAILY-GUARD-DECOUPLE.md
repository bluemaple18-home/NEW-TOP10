# CC 設計審裁決：報牌×容量掃描解耦 — 批准方向（有條件），實作前再審碼

審查者：CC（唯讀 Level A 顧問，本人直讀提案與現役呼叫鏈對照）
對應：`2026-11-27_DAILY-GUARD-DECOUPLE-DESIGN-FOR-CC.md`、`2026-11-27_CC-GO-SHIP-TODAY-AND-OWNER-DISPATCH-DECOUPLE-GUARD.md`（A 解耦為主、B 反轉為輔）

## 裁決：批准設計方向（APPROVE-WITH-CONDITIONS）。這是設計審,不是改碼放行;實作後固定 diff/測試仍須兩名 reviewer + CC 直讀。

### 方向正確（符合 A+B、measured-minimum）
- **A 解耦**：publisher 移出重型 guard 的包覆,只讀指定日期 message/payload/status 固定小檔、在原 receipt lock 下送件,**不再以資源持久 marker 拒絕發布**。✅
- **B 反轉**：純資源計時失敗(preflight/live/final/cadence)只略過觀測、不 latch;真容量超限/卷身分錯誤仍擋;FOG 以**同一原因分類原則**對稱跳輪(不再逐碼比 code22/23)。✅
- **不暴衝**：重用既有 producer/sender/receipt/locks/`reclaim_allowlisted`,不新增 runtime/DB/發送器/治理流程。✅
- 提案對自身限制誠實(「只去 latch 留整輪退出仍可能無貨」「補送不算自然成功」「送件 timeout 仍 UNKNOWN」),可信。

## 實作必須盯死的條件（CC 審碼時逐條驗）

1. **🔴 背景清潔工是這整件事的安全前提,不是後續**：提案自己查到——ai-core 現有維護排程(`com.mattkuo.ai-core.context-health.weekly` 週日 09:00）**根本沒接 TOP10 cache 清潔**。解耦＝把「報牌前全池掃描」這個煞車拿掉;**若沒有真正按既有 24h 回收契約在跑的背景回收,就是拆了煞車卻沒放清潔工→共用快取無限長大→遲早變真容量危險**。故:**解耦與「ai-core 既有維護入口真的接上足頻清潔(持 job lock、只清 allowlist)」必須同批成立**,不可先拆煞車、清潔工列待辦。這條跨 ai-core,須 ai-core/Owner 裁最小排程調整——**不得暗延保留期、不得退回報牌前掃全池**。

2. **🔴 最高風險區＝原因×phase 分類**：讓計時類放行的同時,**不得刪掉 MISSING_VALID(零有效樣本)、unknown-writer、卷身分**保護。timeout＝容量「未確認」,不是「確認安全」。實作須按 reason+phase 精確區分,每條都要正例(純 timeout→略過觀測、業務續跑)＋負例(混真危險/錯卷身分/unknown 寫入→仍擋)。這是最容易改錯的地方,審碼重點。

3. **界定「未確認容量下仍續跑」的寫入上限**：publisher 讀固定小檔、只在 receipt lock 下寫,有界(可)。producer 在「略過觀測」視窗內的寫入也須有界,不能變成完全無容量檢查的無限寫。

4. **送件 timeout 維持 UNKNOWN**：保護收據、只讀遠端核對、禁盲重送(避免 Discord 重複送)。提案已列,守住。

5. **驗收照提案五點,硬證據為準**：真實固定日期 packet 在共用掃描逾時時仍由原 publisher 送達(且 publisher 的 syscall 證據**無全池/project 遍歷**);計時類 daily+FOG 對稱不 latch、混合/真危險仍擋;陳舊/錯日期/換檔/claim 失敗仍拒、UNKNOWN 不重送;背景清潔工真持鎖、只清 allowlist、量測兩週期容量;**自然 17:30 + Discord 全文/message_id/SHA(補送不算)**。

## 界線
- 本裁僅批設計方向;改碼後固定 diff/測試交 CC 直讀 + 兩名 reviewer,經原入口部署、可回退。
- C(熱路徑搬內接碟)另議。FOG 舊 code22 marker 不因新分類自動退役,另依原窄修卡。
- 同一 blocker 第 3 次失敗即停。

## 給 Owner 的一句話
方向是對的——報牌不再被容量掃描綁架。但**最大風險不在報牌端,在「拆了煞車有沒有真的放清潔工」**:ai-core 的背景回收必須同批接上、足頻,否則快取會無聲長大成下一個真危機。這是實作的放行前提,不是收尾項。
