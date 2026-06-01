import dayjs from 'dayjs'
import utc from 'dayjs/plugin/utc'

dayjs.extend(utc)

/** 中国标准时间 UTC+8（无夏令时），与后端 UTC 存库对齐展示 */
const CST_OFFSET_MINUTES = 8 * 60

/**
 * 将后端 ISO 字符串（UTC）或 Unix 毫秒时间戳，格式化为 **中国时间（东八区）**。
 */
export function formatApiDateTimeChina(isoOrMs, pattern = 'YYYY-MM-DD HH:mm') {
  if (isoOrMs == null || isoOrMs === '') return '-'
  const d =
    typeof isoOrMs === 'number'
      ? dayjs.utc(isoOrMs).utcOffset(CST_OFFSET_MINUTES)
      : dayjs.utc(isoOrMs).utcOffset(CST_OFFSET_MINUTES)
  return d.isValid() ? d.format(pattern) : '-'
}
