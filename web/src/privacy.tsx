/* Privacy Notice under Malaysia's Personal Data Protection Act 2010 (PDPA), in English and Bahasa Malaysia
   (s.7(3) asks for both). The same file is used by the console / staff app and the client app. Company and contact
   details come from Settings → Privacy (/api/privacy). Have the company's adviser review the wording before launch. */
import { useEffect, useState } from "react";
import { api } from "./api";

type Lang = "en" | "ms";
type Section = { h: string; p?: string[]; li?: string[] };

const T: Record<Lang, { title: string; intro: (c: string) => string; who: string; clients: Section[]; staff: Section[]; shared: Section[]; contact: string; staffHead: string; clientHead: string; updated: string; switch: string }> = {
  en: {
    title: "Privacy Notice",
    intro: (c) => `${c} ("we") respects your privacy. This notice explains, as required by the Personal Data Protection Act 2010, what personal data we collect through our app, booking and outlet systems, why we use it, who we share it with, and your rights.`,
    who: "Who we are",
    clientHead: "For our clients",
    clients: [
      { h: "What we collect", li: [
        "Your name, mobile number, email, gender, date of birth and preferred outlet.",
        "Your bookings, treatments, packages and sessions, products bought, invoices, payments, refunds and balances.",
        "Treatment and skin notes our beauticians record so they can treat you safely, and your confirmations of treatments done.",
        "Records carried over from our previous system (past sales, payments and treatments). We did not carry over IC or passport numbers, addresses, race, religion or marital status.",
        "If you ask for an e-Invoice: the tax details you give us (TIN, MyKad / passport / business number, address).",
        "Technical data: the device you sign in with, passkey (Face ID / fingerprint) registrations and push-notification tokens. We never receive your fingerprint or face.",
      ] },
      { h: "Why we use it", li: [
        "To book and remind you of appointments, provide treatments, and keep your package and session balances.",
        "To bill you, take payment, refund, and issue receipts and e-Invoices (LHDN MyInvois).",
        "To keep you and our staff safe and to handle questions and complaints.",
        "To meet our legal duties (tax, accounting, consumer protection).",
        "To send you offers and news, only if you agree. You can say no or change your mind at any time, at an outlet or by contacting us.",
      ] },
      { h: "Payments", p: ["Online payments are handled by Stripe. We do not see or keep your full card number; we keep the payment reference, the amount and, at the outlet, the card type, bank and approval code from the terminal slip."] },
    ],
    staffHead: "For our staff",
    staff: [
      { h: "What we collect", li: [
        "Employment details: name, mobile, role, outlet, roster, leave, commission and sales credited to you.",
        "Attendance: the time and outlet of each clock-in and clock-out, the phone you clock in with, your location at the moment you scan (to check you are at the outlet) and, if the company turns it on, a selfie.",
        "Payroll: salary, allowances, statutory numbers (EPF, SOCSO, tax), your MyKad or passport number (stored encrypted, used only in the EPF, PERKESO and LHDN files) and the last 4 digits of your bank account.",
      ] },
      { h: "Why we use it", li: [
        "To run rosters, attendance, leave, commission and payroll, and to pay EPF, SOCSO, EIS, LINDUNG 24 Jam, HRD Corp and PCB as the law requires.",
        "Location is checked only when you scan to clock in or out; we do not track you at other times.",
      ] },
    ],
    shared: [
      { h: "Who we share it with", li: [
        "Service providers that run the system for us: Render (hosting, in Singapore), Stripe (online payments), Apple and Google (push notifications) and our email / SMS provider. They may only use it to provide their service to us.",
        "Government bodies where the law requires: LHDN (e-Invoices, PCB), KWSP, PERKESO and HRD Corp.",
        "Our outlets and HQ staff who need it for their work. Access is limited by role and every change is logged.",
        "We do not sell your personal data.",
      ] },
      { h: "Transfer outside Malaysia", p: ["Our servers are in Singapore, and some providers above may process data in other countries. We use providers that protect personal data to a standard comparable with the PDPA."] },
      { h: "How long we keep it", p: ["As long as you are a client or staff member, and afterwards for as long as tax, accounting and employment laws require (generally 7 years for financial and payroll records). Then we delete or anonymise it."] },
      { h: "Security", p: ["Data is sent over encrypted connections, passwords and sensitive numbers are stored encrypted or hashed, access depends on each person's role, refunds and other sensitive actions need a PIN or HQ approval, and every change is recorded in an audit log."] },
      { h: "Your rights", li: [
        "Ask for a copy of the personal data we hold about you, and ask us to correct it.",
        "Withdraw consent for marketing at any time.",
        "Ask us to limit how we use your data, or to close your account. Some records must be kept by law even after an account is closed.",
        "Make a complaint to us, or to the Personal Data Protection Commissioner of Malaysia.",
        "Giving us your data is voluntary, but without your name and mobile number we cannot book appointments or keep your packages.",
      ] },
    ],
    contact: "Contact us about your personal data",
    updated: "Last updated",
    switch: "Bahasa Malaysia",
  },
  ms: {
    title: "Notis Privasi",
    intro: (c) => `${c} ("kami") menghormati privasi anda. Notis ini menerangkan, seperti yang dikehendaki oleh Akta Perlindungan Data Peribadi 2010, data peribadi yang kami kumpul melalui aplikasi, sistem tempahan dan cawangan kami, tujuan penggunaannya, pihak yang menerimanya dan hak anda.`,
    who: "Siapa kami",
    clientHead: "Untuk pelanggan",
    clients: [
      { h: "Data yang kami kumpul", li: [
        "Nama, nombor telefon bimbit, e-mel, jantina, tarikh lahir dan cawangan pilihan anda.",
        "Tempahan, rawatan, pakej dan sesi, produk yang dibeli, invois, bayaran, bayaran balik dan baki anda.",
        "Catatan rawatan dan kulit yang direkod oleh juruterapi kami supaya rawatan selamat, dan pengesahan rawatan anda.",
        "Rekod daripada sistem lama kami (jualan, bayaran dan rawatan terdahulu). Kami tidak memindahkan nombor KP atau pasport, alamat, bangsa, agama atau status perkahwinan.",
        "Jika anda meminta e-Invois: butiran cukai yang anda berikan (TIN, MyKad / pasport / nombor perniagaan, alamat).",
        "Data teknikal: peranti yang digunakan untuk log masuk, pendaftaran passkey (Face ID / cap jari) dan token pemberitahuan. Kami tidak menerima cap jari atau wajah anda.",
      ] },
      { h: "Tujuan penggunaan", li: [
        "Untuk menempah dan mengingatkan temujanji, memberi rawatan, dan menyimpan baki pakej dan sesi anda.",
        "Untuk mengebil, menerima bayaran, membuat bayaran balik, dan mengeluarkan resit dan e-Invois (LHDN MyInvois).",
        "Untuk keselamatan anda dan kakitangan kami serta mengendalikan pertanyaan dan aduan.",
        "Untuk mematuhi undang-undang (cukai, perakaunan, perlindungan pengguna).",
        "Untuk menghantar tawaran dan berita, hanya jika anda bersetuju. Anda boleh menolak atau menukar keputusan pada bila-bila masa di cawangan atau dengan menghubungi kami.",
      ] },
      { h: "Bayaran", p: ["Bayaran dalam talian dikendalikan oleh Stripe. Kami tidak melihat atau menyimpan nombor kad penuh anda; kami menyimpan rujukan bayaran, jumlah dan, di cawangan, jenis kad, bank dan kod kelulusan daripada slip terminal."] },
    ],
    staffHead: "Untuk kakitangan",
    staff: [
      { h: "Data yang kami kumpul", li: [
        "Butiran pekerjaan: nama, telefon, jawatan, cawangan, jadual tugas, cuti, komisen dan jualan yang dikreditkan kepada anda.",
        "Kehadiran: masa dan cawangan setiap daftar masuk dan keluar, telefon yang digunakan, lokasi anda ketika mengimbas (untuk memastikan anda di cawangan) dan, jika diaktifkan oleh syarikat, swafoto.",
        "Gaji: gaji, elaun, nombor berkanun (KWSP, PERKESO, cukai), nombor MyKad atau pasport anda (disimpan secara tersulit, hanya untuk fail KWSP, PERKESO dan LHDN) dan 4 digit terakhir akaun bank anda.",
      ] },
      { h: "Tujuan penggunaan", li: [
        "Untuk jadual tugas, kehadiran, cuti, komisen dan gaji, dan untuk membayar KWSP, PERKESO, SIP, LINDUNG 24 Jam, HRD Corp dan PCB seperti dikehendaki undang-undang.",
        "Lokasi hanya disemak ketika anda mengimbas untuk daftar masuk atau keluar; kami tidak menjejak anda pada masa lain.",
      ] },
    ],
    shared: [
      { h: "Pihak yang menerima data", li: [
        "Pembekal perkhidmatan yang menjalankan sistem untuk kami: Render (pelayan, di Singapura), Stripe (bayaran dalam talian), Apple dan Google (pemberitahuan) serta pembekal e-mel / SMS kami. Mereka hanya boleh menggunakannya untuk memberi perkhidmatan kepada kami.",
        "Badan kerajaan apabila dikehendaki undang-undang: LHDN (e-Invois, PCB), KWSP, PERKESO dan HRD Corp.",
        "Kakitangan cawangan dan HQ yang memerlukannya untuk tugas mereka. Akses dihadkan mengikut peranan dan setiap perubahan direkodkan.",
        "Kami tidak menjual data peribadi anda.",
      ] },
      { h: "Pemindahan ke luar Malaysia", p: ["Pelayan kami di Singapura, dan sesetengah pembekal di atas mungkin memproses data di negara lain. Kami menggunakan pembekal yang melindungi data peribadi pada tahap setanding dengan APDP."] },
      { h: "Tempoh simpanan", p: ["Selagi anda pelanggan atau kakitangan kami, dan selepas itu selama yang dikehendaki oleh undang-undang cukai, perakaunan dan pekerjaan (biasanya 7 tahun untuk rekod kewangan dan gaji). Kemudian data dipadam atau dijadikan tanpa nama."] },
      { h: "Keselamatan", p: ["Data dihantar melalui sambungan tersulit, kata laluan dan nombor sensitif disimpan secara tersulit, akses bergantung kepada peranan setiap orang, bayaran balik dan tindakan sensitif lain memerlukan PIN atau kelulusan HQ, dan setiap perubahan direkodkan dalam log audit."] },
      { h: "Hak anda", li: [
        "Meminta salinan data peribadi anda yang kami simpan, dan meminta kami membetulkannya.",
        "Menarik balik persetujuan untuk pemasaran pada bila-bila masa.",
        "Meminta kami mengehadkan penggunaan data anda, atau menutup akaun anda. Sesetengah rekod mesti disimpan mengikut undang-undang walaupun selepas akaun ditutup.",
        "Membuat aduan kepada kami, atau kepada Pesuruhjaya Perlindungan Data Peribadi Malaysia.",
        "Memberikan data adalah secara sukarela, tetapi tanpa nama dan nombor telefon anda kami tidak dapat membuat tempahan atau menyimpan pakej anda.",
      ] },
    ],
    contact: "Hubungi kami mengenai data peribadi anda",
    updated: "Kemas kini terakhir",
    switch: "English",
  },
};

function Block({ s }: { s: Section }) {
  return (
    <section style={{ marginBottom: 14 }}>
      <h3 style={{ fontSize: 16, margin: "0 0 6px" }}>{s.h}</h3>
      {s.p?.map((x) => <p key={x} style={{ margin: "0 0 6px", lineHeight: 1.55 }}>{x}</p>)}
      {s.li && <ul style={{ margin: 0, paddingLeft: 20, lineHeight: 1.55 }}>{s.li.map((x) => <li key={x}>{x}</li>)}</ul>}
    </section>
  );
}

export function PrivacyNotice({ show = "all" }: { show?: "all" | "clients" }) {
  const [lang, setLang] = useState<Lang>(() => (navigator.language || "").toLowerCase().startsWith("ms") ? "ms" : "en");
  const [c, setC] = useState<any>({});
  useEffect(() => { api("/privacy").then((r: any) => setC(r.values || {})).catch(() => {}); }, []);
  const t = T[lang];
  const company = c.company || "Séduisant";
  return (
    <div style={{ maxWidth: 760, margin: "0 auto", padding: "24px 18px 60px", color: "#2b3238", fontSize: 15 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 8 }}>
        <h1 style={{ fontSize: 26, margin: 0, flex: 1 }}>{t.title}</h1>
        <button type="button" onClick={() => setLang(lang === "en" ? "ms" : "en")}
          style={{ border: "1px solid #d9cfc8", background: "#fff", borderRadius: 999, padding: "6px 14px", cursor: "pointer" }}>{t.switch}</button>
      </div>
      {c.updated && <div style={{ color: "#8a9399", fontSize: 13, marginBottom: 12 }}>{t.updated}: {c.updated}</div>}
      <p style={{ lineHeight: 1.55 }}>{t.intro(company)}</p>
      <h2 style={{ fontSize: 20, margin: "22px 0 10px" }}>{t.clientHead}</h2>
      {t.clients.map((s) => <Block key={s.h} s={s} />)}
      {show === "all" && <><h2 style={{ fontSize: 20, margin: "22px 0 10px" }}>{t.staffHead}</h2>{t.staff.map((s) => <Block key={s.h} s={s} />)}</>}
      <h2 style={{ fontSize: 20, margin: "22px 0 10px" }}>{lang === "en" ? "For everyone" : "Untuk semua"}</h2>
      {t.shared.map((s) => <Block key={s.h} s={s} />)}
      <section style={{ background: "#f7eeea", borderRadius: 14, padding: 16, marginTop: 10 }}>
        <h3 style={{ fontSize: 16, margin: "0 0 6px" }}>{t.contact}</h3>
        <div style={{ lineHeight: 1.6 }}>
          <b>{company}</b>{c.registration_no && <> ({c.registration_no})</>}<br />
          {c.officer && <>{c.officer}<br /></>}
          {c.address && <>{c.address}<br /></>}
          {c.email && <><a href={`mailto:${c.email}`}>{c.email}</a><br /></>}
          {c.phone && <>{c.phone}<br /></>}
          {!c.email && !c.phone && <span style={{ color: "#8a9399" }}>{lang === "en" ? "Ask at any of our outlets." : "Tanya di mana-mana cawangan kami."}</span>}
        </div>
      </section>
      {show === "clients" && <p style={{ color: "#8a9399", fontSize: 13, marginTop: 16 }}>{lang === "en" ? "Staff: see the full notice in the staff app." : "Kakitangan: lihat notis penuh dalam aplikasi kakitangan."}</p>}
      <p style={{ marginTop: 18 }}><a href="#" onClick={(e) => { e.preventDefault(); history.length > 1 ? history.back() : (location.href = "/"); }}>← {lang === "en" ? "Back" : "Kembali"}</a></p>
    </div>
  );
}
