import React, { useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { BookOpen, ChevronDown } from "lucide-react";
import { PageHeader } from "@/components/PageHeader";
import { ActivationCard } from "@/components/ActivationCard";
import { useAuth } from "@/context/AuthContext";
import { useI18n } from "@/context/I18nContext";
import { API } from "@/lib/api";

/**
 * Learn: plain-language guides (product-alignment work order, 2026-12-10). Every statement describes what the app DOES today:
 *   activation = backend/activation_rules.py · commission = backend/commission.py (rates read live from /settings/public)
 *   15-day first-link rule = backend/homegenie_sharing.py (OD-P08-01) · badges = backend/badges.py (thresholds read live)
 *   rewards: there is no catalogue, so none is described or promised · no team / downline topic exists (retired 2026-12-10).
 * No video is linked: none has been made, so nothing is shown as playable.
 */
const R = "₹";

function topics(lang, x) {
  const hi = lang === "hi";
  const direct = x.direct ?? 30, referral = x.referral ?? 10;
  return [
    { id: "start", t: hi ? "शुरुआत: खरीदारी" : "Getting started: shopping", p: hi ? [
      "खाता बनाकर उत्पाद देखें, कार्ट में डालें और ऑर्डर करें। सभी कीमतों में जीएसटी शामिल है।",
      "आपके लिए उपलब्ध ऑफ़र होम पेज पर दिखते हैं। प्रचार संदेश केवल तब मिलते हैं जब आपने सूचनाएँ पेज में ऑफ़र चालू किए हों; ऑर्डर और खाते की सूचनाएँ इनसे अलग हैं।",
      "किसी होम जीनी के लिंक से आने पर भी आपकी कीमत वही रहती है; होम जीनी का कमीशन आपकी कीमत में नहीं जुड़ता।",
    ] : [
      "Create an account, browse products, add them to your cart and order. All prices include GST.",
      "Offers available to you appear on the home page. Promotional messages reach you only if you turn offers on in Notifications; order and account notices are separate from them.",
      "Arriving through a HomeGenie's link does not change your price; the HomeGenie's commission is not added to what you pay.",
    ] },
    { id: "activation", t: hi ? "सक्रिय होम जीनी कैसे बनें" : "Becoming an active HomeGenie", p: hi ? [
      `${R}2,500 या उससे अधिक (जीएसटी से पहले) का एक ऑर्डर करें। जीएसटी और कैश ऑन डिलीवरी शुल्क नहीं गिने जाते, और कई छोटे ऑर्डर जोड़े नहीं जाते।`,
      "ऑर्डर का भुगतान होना चाहिए (या कैश ऑन डिलीवरी पूरी वसूल होनी चाहिए) और वह रद्द या रिफ़ंड नहीं होना चाहिए। फिर हमारी टीम उसकी समीक्षा कर आपका खाता सक्रिय करती है; यह अपने-आप नहीं होता।",
      "केवल खाता बनाने से होम जीनी लाभ नहीं मिलते। कार्ट में आप देख सकती हैं कि आपका ऑर्डर जीएसटी से पहले कितने का है।",
    ] : [
      `Place one order of ${R}2,500 or more before GST. GST and the cash-on-delivery fee do not count, and several smaller orders are not added together.`,
      "The order must be paid (or its cash on delivery fully collected) and not cancelled or refunded. Our team then reviews it and activates your account; it is not automatic.",
      "Creating an account alone gives no HomeGenie benefits. Your cart shows how much your order is worth before GST.",
    ] },
    { id: "commission", t: hi ? "कमीशन कैसे काम करता है" : "How commission works", p: hi ? [
      `जब कोई ग्राहक आपके उत्पाद लिंक से योग्य खरीदारी करता है, तो आपको जीएसटी से पहले की कीमत का ${direct}% डायरेक्ट बिक्री कमीशन मिलता है।`,
      `रेफ़रल कमीशन (${referral}%) उस सक्रिय होम जीनी को मिलता है जिसने विक्रेता होम जीनी को जोड़ा था, उसी बिक्री पर। केवल किसी को जोड़ने से कभी कुछ नहीं मिलता।`,
      "आपकी अपनी खरीदारी पर कोई कमीशन नहीं मिलता। कोई टीम या डाउनलाइन कमीशन नहीं है।",
      "कमीशन पहले 'लंबित' रहता है और डिलीवरी व वापसी अवधि के बाद जारी होता है। रिफ़ंड या रद्द होने पर वह वापस लिया जाता है।",
    ] : [
      `When a customer makes an eligible purchase through your product link, you get a ${direct}% direct sales commission on the price before GST.`,
      `Referral commission (${referral}%) goes to the active HomeGenie who introduced the selling HomeGenie, on that same sale. Introducing someone never earns anything on its own.`,
      "Your own purchases do not earn commission. There is no team or downline commission.",
      "Commission starts as pending and is released after delivery and the return window. If the order is refunded or cancelled, it is taken back.",
    ] },
    { id: "links", t: hi ? "उत्पाद लिंक बनाना और शेयर करना" : "Creating and sharing product links", p: hi ? [
      "'उत्पाद शेयर करें' में कोई उत्पाद चुनें और 'मेरा लिंक पाएँ' दबाएँ। हर उत्पाद का आपका अपना लिंक और QR कोड होता है।",
      "व्हाट्सऐप, फ़ेसबुक या अन्य ऐप खुलते हैं; पोस्ट तभी शेयर होती है जब आप वहाँ भेजें। लिंक कॉपी करने पर ऐप पुष्टि दिखाता है।",
      "जब कोई एडमिन किसी प्रचार को शेयर करने की अनुमति देता है, वह 'प्रचार' टैब में दिखता है।",
    ] : [
      "In Share products, choose a product and tap Get my link. Each product has your own link and QR code.",
      "WhatsApp, Facebook or another app opens; a post is shared only when you send it there. Copying shows a confirmation only when the copy worked.",
      "When an admin allows a promotion to be shared, it appears in the Promotions tab.",
    ] },
    { id: "referral", t: hi ? "रेफ़रल खरीदारी और 15 दिन का नियम" : "Referral purchases and the 15-day rule", p: hi ? [
      "जिस होम जीनी का लिंक ग्राहक ने पहले खोला, वही 15 दिनों तक उस ग्राहक के ऑर्डर के लिए गिना जाता है। बाद का कोई और लिंक उसे नहीं बदलता।",
      "15 दिन लिंक खोलने के समय से गिने जाते हैं; लिंक दोबारा खोलने या साइन इन करने से अवधि नहीं बढ़ती। 15 दिन के बाद के ऑर्डर पर कमीशन नहीं मिलता।",
      "ग्राहक कभी भी खरीदारी कर सकता है; 15 दिन केवल कमीशन तय करते हैं। आपको ग्राहकों के नाम या संपर्क नहीं दिखते।",
    ] : [
      "The HomeGenie whose link a customer opened first counts for that customer's orders for 15 days. A later link from anyone else does not replace it.",
      "The 15 days run from when the link was opened; opening it again or signing in does not extend them. Orders after the 15 days earn no commission.",
      "Customers can shop at any time; the 15 days only decide commission. You never see customers' names or contact details.",
    ] },
    { id: "points", t: hi ? "पॉइंट्स और कमाई देखना" : "Tracking points and earnings", p: hi ? [
      "कमीशन होम जीनी पॉइंट्स के रूप में जमा होता है: 1 पॉइंट = ₹1। 'उत्पाद शेयर करें' के 'कमाई' टैब और वॉलेट में लंबित, जारी और वापस लिए गए पॉइंट्स दिखते हैं।",
      "जारी पॉइंट्स के लिए आप निकासी नियमों के अनुसार निकासी का अनुरोध कर सकती हैं।",
    ] : [
      "Commission is credited as HomeGenie Points: 1 point = ₹1. The Earnings tab in Share products and your wallet show pending, released and reversed points.",
      "You can ask to withdraw released points under the withdrawal rules.",
    ] },
    { id: "badges", t: hi ? "मासिक बैज (व्यक्तिगत उपलब्धि)" : "Monthly badges (personal milestones)", p: hi ? [
      `बैज इस महीने आपके लिंक से हुई भुगतान की गई बिक्री के मूल्य (जीएसटी से पहले) पर मिलते हैं${x.tiers ? `: ${x.tiers}` : ""}।`,
      "बैज केवल मान्यता हैं: वे कमीशन दर नहीं बदलते, पॉइंट्स नहीं देते और टीम या किसी को जोड़ने पर निर्भर नहीं हैं।",
    ] : [
      `Badges follow the value (before GST) of paid sales through your links this month${x.tiers ? `: ${x.tiers}` : ""}.`,
      "Badges are recognition only: they do not change your commission rate, add points or depend on a team or on introducing anyone.",
    ] },
    { id: "rewards", t: hi ? "रिवॉर्ड" : "Rewards", p: hi ? [
      "अभी कोई रिवॉर्ड सूची नहीं है, इसलिए पॉइंट्स को वस्तुओं से नहीं बदला जा सकता। यदि रिवॉर्ड जोड़े जाते हैं, तो हर रिवॉर्ड अपने आवश्यक पॉइंट्स और उपलब्धता के साथ 'रिवॉर्ड' में दिखेगा। अभी किसी रिवॉर्ड का वादा नहीं है।",
    ] : [
      "There is no rewards catalogue yet, so points cannot be exchanged for items. If rewards are added, each will appear in Rewards with the points it needs and whether it is available. No reward is promised today.",
    ] },
    { id: "tips", t: hi ? "शेयर करने के सुझाव और सहायता" : "Sharing tips and help", p: hi ? [
      "केवल उन्हीं उत्पादों को शेयर करें जिन पर आपको भरोसा है, और केवल उन लोगों से जो आपसे सुनना चाहते हैं। कमाई या परिणाम का वादा न करें।",
      "किसी ऑर्डर, भुगतान या खाते के प्रश्न के लिए सहायता पेज देखें।",
    ] : [
      "Share only products you trust, and only with people who want to hear from you. Never promise earnings or results.",
      "For any order, payment or account question, open the Support page.",
    ] },
  ];
}

export default function Learn() {
  const { lang } = useI18n();
  const { user } = useAuth();
  const { hash } = useLocation();
  const [x, setX] = useState({});
  useEffect(() => {
    API.get("/settings/public").then(({ data }) => setX((v) => ({ ...v, direct: data.commission_direct_pct, referral: data.commission_referral_pct }))).catch(() => {});
    if (user?.role === "distributor") {
      API.get("/dashboard").then(({ data }) => {
        const tiers = (data.badge?.tiers || []).map((b) => `${b.name} ${R}${Number(b.sales).toLocaleString("en-IN")}`).join(" · ");
        setX((v) => ({ ...v, tiers }));
      }).catch(() => {});
    }
  }, [user?.role]);
  const list = topics(lang, x);
  const open = (hash || "").replace("#", "");
  const customer = user?.role === "customer";
  const hi = lang === "hi";
  return (
    <div className="mx-auto max-w-3xl space-y-5" data-testid="learn-page">
      <PageHeader title={hi ? "सीखें" : "Learn"} subtitle={hi ? "सरल गाइड: खरीदारी, होम जीनी बनना, शेयर करना, कमीशन, पॉइंट्स और बैज।" : "Simple guides: shopping, becoming a HomeGenie, sharing, commission, points and badges."} icon={BookOpen} />
      {customer && <p className="hg-card p-4 text-sm text-muted2" data-testid="learn-customer-note">{hi ? "आपका ग्राहक खाता है। होम जीनी विषय केवल होम जीनी खातों पर लागू होते हैं।" : "You have a customer account. The HomeGenie topics apply only to HomeGenie accounts."}</p>}
      <nav aria-label={hi ? "विषय" : "Topics"} className="flex flex-wrap gap-2" data-testid="learn-toc">
        {list.map((tp) => <a key={tp.id} href={`#${tp.id}`} className="hg-tile rounded-full px-3 py-1.5 text-xs font-medium text-ink">{tp.t}</a>)}
      </nav>
      {list.map((tp) => (
        <details key={tp.id} id={tp.id} open={!open || open === tp.id} className="hg-card group p-5" data-testid={`learn-${tp.id}`}>
          <summary className="flex cursor-pointer list-none items-center justify-between gap-3 font-display text-lg font-semibold text-ink">
            <h2>{tp.t}</h2><ChevronDown size={18} aria-hidden className="shrink-0 transition-transform group-open:rotate-180" />
          </summary>
          <div className="mt-3 space-y-2 text-sm text-muted2">
            {tp.p.map((line, i) => <p key={i}>{line}</p>)}
            {tp.id === "activation" && user?.role === "distributor" && <div className="pt-2"><ActivationCard compact /></div>}
            {tp.id === "links" && user?.role === "distributor" && <Link to="/app/studio" className="inline-block pt-1 font-medium text-hg-violet dark:text-hg-lavender">{hi ? "उत्पाद शेयर करें खोलें" : "Open Share products"}</Link>}
            {tp.id === "tips" && <Link to="/legal/support" className="inline-block pt-1 font-medium text-hg-violet dark:text-hg-lavender">{hi ? "सहायता" : "Support"}</Link>}
          </div>
        </details>
      ))}
    </div>
  );
}
