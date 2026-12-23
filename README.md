# Room Thermal Compare (v0.1, experimental)

Compare how fast each room loses heat, warms from the sun for free, and responds to heating, relative to the other rooms and to outdoors. No assumed COP.

## Credit
Built on the idea of **[Home Performance](https://github.com/Hugofromfrance/home_performance)** by Hugo (@Hugofromfrance), MIT licensed. This is a separate integration with a different calculation; the original is credited in `LICENSE`. Full description of the calculation: [docs/METHOD.md](docs/METHOD.md).

## HACS
HACS → ⋮ → Custom repositories → add this repository URL, category *Integration*. Or copy `custom_components/room_thermal` manually.

---
(בעברית)

אינטגרציה חדשה ל-Home Assistant, נפרדת מ-Home Performance (שיכולה להישאר מותקנת). נגזרת ברעיון שלה (MIT, Hugofromfrance), אבל בלי הנחת COP. תיעוד מלא: docs/METHOD.md.

## מה היא מחשבת
לכל חדר, לפי ממוצעים שעתיים מהיסטוריית ה-Recorder (14 יום, מתעדכן כל שעה):

    dT/dt = a·(חוץ − T) + b·(חדרים אחרים − T) + s·שמש + p·הספק_חשמלי

- **a** קצב איבוד לחוץ, **b** חילוף חום עם שאר החדרים (ממוצע החדרים שלא מחוממים באותה שעה).
- **s** התחממות טבעית מהשמש, ללא אנרגיה (גובה שמש מחושב מקואורדינטות HA).
- **p** תגובה לחימום (°C לשעה לכל קוט"ש חשמלי). כולל COP וקיבול החדר, לכן **W לכל מעלה = (a+b)/p** הוא מדד בלי הנחת COP.
- a, b, s נאמדים רק בשעות בלי חימום (וגם שעתיים אחרי); p רק בשעות חימום.
- הציונים "ביחס לחדרים אחרים" = 100 × ערך החדר / חציון החדרים (רק חדרים ברמת ביטחון בינונית/גבוהה).

## התקנה
1. העתק `custom_components/room_thermal` ל-`/config/custom_components/`, הפעל מחדש את HA.
2. הגדרות → מכשירים ושירותים → הוסף אינטגרציה → Room Thermal Compare.
3. בחר חיישן טמפרטורה חיצוני, ואז הוסף חדרים (לפחות 2): שם, חיישן טמפרטורה, ואופציונלית חיישן הספק (W) **או מונה אנרגיה (kWh)** של המזגן. חדר בלי חיישן הספק נחשב לא מחומם.

## מגבלות
- חיישן שמודד ברזולוציה גסה (למשל חיישן סביבה של המזגן) או שמושפע מהמזגן עצמו נותן ביטחון נמוך.
- החוץ: חיישן שבשמש מעוות את גורם השמש.
- a ו-b קשורים זה בזה; מסתמכים על a+b ועל ההשוואה בין החדרים, לא על הפיצול המדויק.
- לא נבדק בתוך HA חי, רק על סימולציה ועל נתוני ההיסטוריה של הבית (ראה tests/).
