import React, { useState, useEffect } from 'react';
import { commissionTiersText } from '../commissionText';
import { Image as ImageIcon, CheckCircle2, PackageCheck, Info } from 'lucide-react';
import api from '../api/index';
import { formatApiError } from '../errorMessage';
import { useToast } from '../vendor/components/ui/Toast';
import MissionTermsModal from './MissionTermsModal';

export default function ApplyPage() {
  const { toast } = useToast();
  const user_id = localStorage.getItem('userId');
  const koc_id = localStorage.getItem('kocId');
  const [activeTab, setActiveTab] = useState('pending');
  const [showModal, setShowModal] = useState(false);
  const [currentTask, setCurrentTask] = useState(null);
  // 正在看申請條款的任務；每次申請都要先讀完條款並同意
  const [termsTarget, setTermsTarget] = useState(null);
  const [pendingProducts, setPendingProducts] = useState([]);
  const [appliedProducts, setAppliedProducts] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    const controller = new AbortController();

    const fetchData = async () => {
      setLoading(true);

      if (!user_id) {
        setError('找不到登入資訊，請重新登入後再試');
        setLoading(false);
        return;
      }

      try {
        const [availableRes, appliedRes] = await Promise.all([
          api.get('/koc/application/getAvailableList', {
            params: { user_id },
            signal: controller.signal
          }),
          api.get('/koc/application/getAppliedList', {
            params: { user_id },
            signal: controller.signal
          })
        ]);

        if (availableRes.data.success) {
          setPendingProducts(availableRes.data.campaigns.map(c => ({
            id: c.campaign_id,
            order_id: c.order_id,
            name: c.campaign_name,
            apply_status: c.apply_status,
            recruitLimit: c.recruit_limit,
            approvedCount: c.approved_count,
            isFull: c.is_full,
            commission: c.commission || null,
          })));
        }

        if (appliedRes.data.success) {
          setAppliedProducts(appliedRes.data.campaigns.map(c => ({
            id: c.application_id,
            name: c.campaign_name,
            image: c.campaign_image,
          })));
        }
      } catch (err) {
        if (err.name !== 'CanceledError' && err.name !== 'AxiosError') {
          setError('載入失敗，請稍後再試');
          console.error(err);
        }
      } finally {
        setLoading(false);
      }
    };

    fetchData();
    return () => controller.abort();
  }, [user_id]);

  const handleApply = (product) => {
    if (!koc_id) {
      toast.error('找不到 KOC 身分資訊，請重新登入或重新切換 KOC 身分後再試');
      return;
    }
    setTermsTarget(product);
  };

  // 條款視窗按下「同意並申請」後才真的送出；失敗時丟錯誤讓視窗顯示訊息
  const submitApply = async (termsVersion) => {
    const product = termsTarget;
    let res;
    try {
      res = await api.post('/koc/application/applyMission', {
        koc_id: koc_id,
        campaign_id: product.id,
        order_id: product.order_id,
        agree_terms: true,
        terms_version: termsVersion,
      });
    } catch (err) {
      console.error(err);
      throw new Error(formatApiError(err?.response?.data?.err) || '申請失敗，請稍後再試');
    }

    if (!res.data.success) {
      throw new Error(formatApiError(res.data.err) || '申請失敗');
    }
    setTermsTarget(null);
    setCurrentTask(product);
    setPendingProducts(prev => prev.filter(p => p.id !== product.id));
    setAppliedProducts(prev => [
      { ...product, status: '確認中' },
      ...prev
    ]);
    setShowModal(true);
  };

  const currentList = activeTab === 'pending' ? pendingProducts : appliedProducts;

  if (error) return (
    <div className="flex items-center justify-center py-20 text-red-500 font-bold text-sm md:text-base">
      {error}
    </div>
  );

  return (
    <div className="animate-in fade-in duration-500 max-w-5xl mx-auto p-4 md:p-0 pb-12">
      <h2 className="text-2xl md:text-[28px] font-display font-bold mb-6 md:mb-10 text-ink">代言申請區</h2>

      {/* 頂部提示卡片 */}
      <div className="mb-6 md:mb-8 rounded-2xl md:rounded-[1.5rem] border border-edge bg-mist px-4 md:px-6 py-4 md:py-5 shadow-sm">
        <div className="flex items-start gap-3 md:gap-4">
          <div className="mt-0.5 grid h-8 w-8 md:h-10 md:w-10 shrink-0 place-items-center rounded-full bg-brand-soft text-brand">
            <PackageCheck size={18} className="md:w-5 md:h-5" />
          </div>
          <div>
            <div className="font-bold text-ink text-sm md:text-base">完成訂單後，即可解鎖對應商品的代言任務</div>
            <div className="mt-1 md:mt-1.5 text-xs md:text-sm leading-relaxed text-muted">
              商品送達後，請先到「我的訂單」確認收貨並完成訂單；系統確認你已收到商品後，
              該商品目前可申請的代言活動才會出現在「待申請」列表。
            </div>
          </div>
        </div>
      </div>

      <div className="flex gap-2.5 md:gap-4 mb-6 md:mb-10 w-full sm:w-auto">
        <button
          onClick={() => setActiveTab('pending')}
          className={`flex-1 sm:flex-none px-6 md:px-8 py-2 md:py-2.5 rounded-xl md:rounded-full font-bold text-sm transition-all shadow-sm ${
            activeTab === 'pending'
              ? 'bg-brand text-white'
              : 'bg-white border border-edge text-muted hover:bg-cream'
          }`}
        >
          待申請
        </button>
        <button
          onClick={() => setActiveTab('applied')}
          className={`flex-1 sm:flex-none px-6 md:px-8 py-2 md:py-2.5 rounded-xl md:rounded-full font-bold text-sm transition-all shadow-sm ${
            activeTab === 'applied'
              ? 'bg-brand text-white'
              : 'bg-white border border-edge text-muted hover:bg-cream'
          }`}
        >
          已申請
        </button>
      </div>

      {/* 清單區域 */}
      <div className="bg-white rounded-2xl md:rounded-3xl border border-edge shadow-sm overflow-hidden">
        
        <div className="hidden md:flex justify-between items-center bg-mist border-b border-edge px-10 py-4 text-sm font-bold text-muted">
          <div>任務</div>
          <div>{activeTab === 'applied' ? '狀態' : '動作'}</div>
        </div>

        <div className="flex flex-col">
          {/* 狀態 1：資料載入中 (顯示骨架屏 Skeleton) */}
          {loading ? (
            [1, 2].map((n) => (
              <div key={n} className="flex flex-col md:flex-row md:items-center justify-between px-5 py-4 md:px-10 md:py-6 border-b border-edge animate-pulse gap-4 md:gap-0">
                <div className="flex items-center gap-4 md:gap-6 flex-1 pr-0 md:pr-8">
                  <div className="w-[64px] h-[48px] md:w-[88px] md:h-[64px] bg-edge rounded-xl flex-shrink-0" />
                  <div className="h-4 md:h-6 bg-edge rounded-lg w-full max-w-[200px]" />
                </div>
                <div className="w-full md:w-[100px] h-9 bg-edge rounded-xl md:rounded-2xl flex-shrink-0" />
              </div>
            ))
          ) : currentList.length > 0 ? (
            /* 狀態 2：載入完畢且有資料 */
            currentList.map((product, i) => (
              <div
                key={product.id}
                className={`flex flex-col md:flex-row md:items-center justify-between px-5 py-4 md:px-10 md:py-6 hover:bg-mist transition-colors gap-4 md:gap-0 ${
                  i !== currentList.length - 1 ? 'border-b border-edge' : ''
                }`}
              >
                {/* 左側：商品圖文 */}
                <div className="flex items-center gap-4 md:gap-6 flex-1 pr-0 md:pr-8">
                  <div className="w-[64px] h-[48px] md:w-[88px] md:h-[64px] bg-cream rounded-xl flex-shrink-0 flex items-center justify-center border border-edge">
                    <ImageIcon className="text-muted/50 md:w-6 md:h-6 w-5 h-5" />
                  </div>
                  <div>
                    <div className="font-bold text-ink leading-snug">
                      {product.name}
                    </div>
                    {activeTab === 'pending' && product.recruitLimit != null && (
                      <div className="mt-1 text-xs font-bold text-muted">
                        招募進度 {product.approvedCount}/{product.recruitLimit} 人
                      </div>
                    )}
                    {/* 分潤條件：申請前就看得到是固定還是階層式、各層幾 % */}
                    {activeTab === 'pending' && product.commission && (
                      <div className="mt-1 text-xs font-bold text-brand">
                        分潤 {product.commission.label}
                        {commissionTiersText(product.commission) && (
                          <span className="block mt-0.5 text-[11px] font-medium text-muted">
                            {commissionTiersText(product.commission)}
                          </span>
                        )}
                      </div>
                    )}
                  </div>
                </div>

                {/* 右側：按鈕 / 狀態 */}
                <div className="flex-shrink-0 w-full md:w-[120px] text-center md:text-right">
                  {activeTab === 'pending' ? (
                    product.isFull ? (
                      <span className="text-sm font-bold text-muted bg-edge px-6 py-2 rounded-xl">
                        已額滿
                      </span>
                    ) : (
                      <button
                        onClick={() => handleApply(product)}
                        className="bg-brand text-white px-8 py-3 rounded-2xl text-sm font-bold hover:bg-brand-dark transition-all active:scale-95 shadow-sm"
                      >
                        申請任務
                      </button>
                    )
                  ) : (
                    <span className="inline-block w-full md:w-auto text-xs md:text-sm font-bold text-brand bg-brand-soft px-6 py-2.5 md:py-2 rounded-xl text-center">
                      已申請
                    </span>
                  )}
                </div>
              </div>
            ))
          ) : (
            /* 狀態 3：載入完畢且確實「沒有資料」才顯示 */
            <div className="px-6 py-12 md:px-10 md:py-16 text-center">
              {activeTab === 'pending' ? (
                <div className="mx-auto max-w-lg">
                  <Info size={24} className="mx-auto mb-2.5 md:mb-3 text-brand md:w-7 md:h-7" />
                  <div className="font-bold text-ink text-sm md:text-base">目前沒有可申請的代言任務</div>
                  <div className="mt-2 text-xs md:text-sm font-medium leading-relaxed text-muted">
                    如果你已經購買商品，請確認對應訂單是否已完成。
                    完成訂單後，符合資格且仍在招募期間的代言任務才會出現在這裡。
                  </div>
                  <button
                    type="button"
                    onClick={() => window.location.assign('/orders')}
                    className="mt-4 md:mt-5 w-full sm:w-auto rounded-xl md:rounded-full border border-ink bg-white px-6 py-2.5 text-sm font-bold text-ink transition-colors hover:bg-ink hover:text-white"
                  >
                    前往我的訂單
                  </button>
                </div>
              ) : (
                <div className="font-bold text-muted text-sm md:text-base">目前沒有已申請紀錄</div>
              )}
            </div>
          )}
        </div>
      </div>

      {termsTarget && (
        <MissionTermsModal
          campaignName={termsTarget.name}
          onClose={() => setTermsTarget(null)}
          onConfirm={submitApply}
        />
      )}

      {/* 申請成功彈窗 */}
      {showModal && currentTask && (
        <div className="fixed inset-0 bg-ink/40 backdrop-blur-sm flex items-center justify-center z-[100] animate-in fade-in duration-300 p-4">
          <div className="bg-white rounded-2xl md:rounded-[2rem] p-8 md:p-12 max-w-md w-full shadow-2xl text-center animate-in zoom-in-95 duration-300 border border-edge">
            <div className="mb-4 md:mb-6 flex justify-center">
              <CheckCircle2 size={48} className="text-brand md:w-16 md:h-16" />
            </div>
            <h4 className="text-xl md:text-2xl font-black text-ink mb-6 md:mb-8 leading-snug">
              {currentTask.name}<br />已申請成功
            </h4>
            <button
              onClick={() => setShowModal(false)}
              className="bg-brand text-white w-full py-3.5 md:py-4 rounded-xl md:rounded-2xl font-bold text-base md:text-lg hover:bg-brand-dark transition-all active:scale-95 shadow-lg"
            >
              確認
            </button>
          </div>
        </div>
      )}
    </div>
  );
}