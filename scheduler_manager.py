from datetime import datetime, timedelta
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import func

from db_config import get_db_session
from institutional_fetcher import InstitutionalFetcher
from models import DailyPrice, Stock
from stock_list_manager import StockListManager
from price_fetcher import PriceFetcher

INSTITUTIONAL_HISTORY_START_DATE = "2016-01-01"


class SchedulerManager:
    def __init__(self):
        # 取得統一的資料庫連線
        self.SessionLocal = get_db_session()
        self.list_manager = StockListManager(self.SessionLocal)
        self.price_fetcher = PriceFetcher(self.SessionLocal)
        self.institutional_fetcher = InstitutionalFetcher(self.SessionLocal)
        
        self.scheduler = BlockingScheduler(timezone="Asia/Taipei")

    def run_manual_update(self):
        """
        【單次手動更新
        執行完整的名單爬取與歷史資料(2010年至今)更新
        """
        print(f"\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 🌟 開始執行【全量資料更新】任務...")
        
        self.list_manager.update_taiwan50_list()
        target_stocks = self.list_manager.get_target_stocks()
        
        start_date = "2010-01-01"
        end_date = datetime.now().strftime("%Y-%m-%d")
        
        self.price_fetcher.update_prices(target_stocks, start_date, end_date)
        print("✅ 【全量資料更新】任務完成！")

    @staticmethod
    def _month_ranges(start_date, end_date):
        current = start_date.replace(day=1)
        while current <= end_date:
            next_month = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
            month_start = max(current, start_date)
            month_end = min(next_month - timedelta(days=1), end_date)
            yield month_start, month_end
            current = next_month

    def run_institutional_update(self):
        """補齊 2016 年至今的三大法人資料，前端回測只讀 DB。"""
        print(f"\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 🏦 開始補齊【三大法人資料】...")

        with self.SessionLocal() as session:
            stocks = session.query(Stock.stock_code).filter(Stock.is_index != True).all()
            stock_codes = [row.stock_code for row in stocks]

            range_rows = session.query(
                DailyPrice.stock_code,
                func.min(DailyPrice.date),
                func.max(DailyPrice.date),
            ).filter(
                DailyPrice.stock_code.in_(stock_codes)
            ).group_by(DailyPrice.stock_code).all()
            ranges = {stock_code: (start_date, end_date) for stock_code, start_date, end_date in range_rows}

        history_start = datetime.strptime(INSTITUTIONAL_HISTORY_START_DATE, "%Y-%m-%d").date()
        today = datetime.now().date()
        missing_price_codes = [stock_code for stock_code in stock_codes if stock_code not in ranges]
        for stock_code in missing_price_codes:
            print(f"略過 {stock_code}: 尚無價格資料")

        total_count = 0
        for month_start, month_end in self._month_ranges(history_start, today):
            active_codes = [
                stock_code
                for stock_code, (price_start, price_end) in ranges.items()
                if price_start <= month_end and price_end >= month_start
            ]
            count = self.institutional_fetcher.fetch_and_save_many(
                active_codes,
                month_start.strftime("%Y-%m-%d"),
                month_end.strftime("%Y-%m-%d"),
            )
            total_count += count
            print(
                f"✅ 三大法人爬蟲 {month_start.strftime('%Y-%m')} 成功 "
                f"({month_start} ~ {month_end})，股票 {len(active_codes)} 檔，新增 {count} 筆"
            )

        print(f"✅ 三大法人資料補齊完成，本次新增 {total_count} 筆")

        print("✅ 【三大法人資料】補齊完成！")

    def job_monthly_full_update(self):
        """[每月任務] 每個月初重新整理一次"""
        # 直接呼叫寫好的全量更新邏輯，避免程式碼重複
        self.run_manual_update() 

    def job_daily_price_update(self):
        """[每日任務] 僅抓取最近幾天的收盤價來補齊資料"""
        print(f"\n[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 📈 開始執行【每日收盤更新】任務...")
        
        target_stocks = self.list_manager.get_target_stocks()
        
        # 往前推 100 天確保補齊週末或假日缺口
        start_date = (datetime.now() - timedelta(days=100)).strftime("%Y-%m-%d")
        end_date = datetime.now().strftime("%Y-%m-%d")
        
        self.price_fetcher.update_prices(target_stocks, start_date, end_date)
        print("✅ 【每日收盤更新】任務完成！")

    def start(self):
        """設定時間並啟動排程"""
        self.scheduler.add_job(
            self.job_monthly_full_update, 
            trigger=CronTrigger(day='1', hour='16', minute='0')
        )
        
        self.scheduler.add_job(
            self.job_daily_price_update, 
            trigger=CronTrigger(day_of_week='mon-fri', hour='15', minute='0')
        )
        
        print("🕒 排程管理員已啟動 (按 Ctrl+C 停止)...")
        print("\n🚀 初次啟動排程，強制先執行一次全量初始化...")
        self.run_manual_update()
        
        # 進入無窮迴圈，開始背景監聽
        self.scheduler.start()

if __name__ == "__main__":
    manager = SchedulerManager()
    manager.start()
