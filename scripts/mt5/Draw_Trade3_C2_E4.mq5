//+------------------------------------------------------------------+
//|                                            Draw_Trade3_C2_E4.mq5 |
//|     Draws Trade #3 (2026-01-20 -> 01-21) Entry, Initial SL, MAE, |
//|     1R BE, Trailing SL Staircase, Peak, TP Ceiling & Exit on MT5 |
//+------------------------------------------------------------------+
#property copyright "XAUUSD AI Trader v2.1"
#property version   "1.00"
#property script_show_inputs false

void DrawHLine(const string name, double price, color clr, ENUM_LINE_STYLE style, int width, const string desc)
{
   ObjectDelete(0, name);
   ObjectCreate(0, name, OBJ_HLINE, 0, 0, price);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_STYLE, style);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, width);
   ObjectSetString(0, name, OBJPROP_TEXT, desc);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, true);
}

void DrawVLine(const string name, datetime t, color clr, ENUM_LINE_STYLE style, const string desc)
{
   ObjectDelete(0, name);
   ObjectCreate(0, name, OBJ_VLINE, 0, t, 0);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_STYLE, style);
   ObjectSetString(0, name, OBJPROP_TEXT, desc);
}

void DrawSeg(const string name, datetime t1, double p1, datetime t2, double p2, color clr, int width)
{
   ObjectDelete(0, name);
   ObjectCreate(0, name, OBJ_TREND, 0, t1, p1, t2, p2);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, width);
   ObjectSetInteger(0, name, OBJPROP_RAY_RIGHT, false);
}

void DrawTextLabel(const string name, datetime t, double price, color clr, const string txt)
{
   ObjectDelete(0, name);
   ObjectCreate(0, name, OBJ_TEXT, 0, t, price);
   ObjectSetString(0, name, OBJPROP_TEXT, txt);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, 9);
}

void OnStart()
{
   datetime tSignal   = D'2026.01.20 10:59';
   datetime tEntry    = D'2026.01.20 11:00';
   datetime tMAE      = D'2026.01.20 15:33';
   datetime tBE       = D'2026.01.20 19:51';
   datetime tTrailA   = D'2026.01.21 01:47';
   datetime tTrailB   = D'2026.01.21 03:55';
   datetime tTrailC   = D'2026.01.21 06:55';
   datetime tPeak     = D'2026.01.21 08:27';
   datetime tExit     = D'2026.01.21 08:56';

   double donchian20  = 4722.51;
   double entryPx     = 4729.86;
   double initSL      = 4700.73;
   double maePx       = 4715.07;
   double beSL        = 4729.86;
   double slA         = 4745.32;
   double slB         = 4808.35;
   double slC         = 4835.11;
   double trailSL     = 4852.49;
   double peakPx      = 4888.07;
   double exitPx      = 4852.44;
   double tpCeiling   = 5013.86;

   // Horizontal reference lines
   DrawHLine("T3_DONCHIAN20", donchian20, clrSilver, STYLE_DOT, 1, "Donchian20 High 4722.51");
   DrawHLine("T3_ENTRY_PX",   entryPx,    clrDodgerBlue, STYLE_DASH, 1, "BUY 0.01 @ 4729.86 (Ask)");
   DrawHLine("T3_INIT_SL",    initSL,     clrRed, STYLE_DASH, 1, "Initial SL 4700.73");
   DrawHLine("T3_TRAIL_SL",   trailSL,    clrLime, STYLE_DOT, 1, "Final Trail SL 4852.49");
   DrawHLine("T3_TP_CEIL",    tpCeiling,  clrGold, STYLE_DOT, 1, "TP Ceiling 5013.86 (20x ATR)");

   // Vertical event markers (MT5 Server Time)
   DrawVLine("T3_SIG_V",   tSignal, clrOrange, STYLE_DOT, "H1 Signal 10:59");
   DrawVLine("T3_ENTRY_V", tEntry,  clrDodgerBlue, STYLE_SOLID, "Entry M1 11:00");
   DrawVLine("T3_MAE_V",   tMAE,    clrTomato, STYLE_DOT, "MAE Low 15:33 (-$14.84)");
   DrawVLine("T3_BE_V",    tBE,     clrAqua, STYLE_DOT, "1R BE 19:51");
   DrawVLine("T3_EXIT_V",  tExit,   clrLime, STYLE_SOLID, "Exit M1 08:56 (+$122.53)");

   // Entry & Exit arrows
   ObjectDelete(0, "T3_ARROW_BUY");
   ObjectCreate(0, "T3_ARROW_BUY", OBJ_ARROW_BUY, 0, tEntry, entryPx);
   ObjectSetInteger(0, "T3_ARROW_BUY", OBJPROP_COLOR, clrDodgerBlue);
   ObjectSetInteger(0, "T3_ARROW_BUY", OBJPROP_WIDTH, 3);

   ObjectDelete(0, "T3_ARROW_EXIT");
   ObjectCreate(0, "T3_ARROW_EXIT", OBJ_ARROW_SELL, 0, tExit, exitPx);
   ObjectSetInteger(0, "T3_ARROW_EXIT", OBJPROP_COLOR, clrLime);
   ObjectSetInteger(0, "T3_ARROW_EXIT", OBJPROP_WIDTH, 3);

   // Trailing SL Staircase path (Initial -> 1R BE -> Overnight Surge -> Final Trail)
   DrawSeg("T3_SL_1", tEntry,  initSL,  tBE,     initSL,  clrRed, 2);
   DrawSeg("T3_SL_2", tBE,     initSL,  tBE,     beSL,    clrAqua, 2);
   DrawSeg("T3_SL_3", tBE,     beSL,    tTrailA, slA,     clrOrange, 2);
   DrawSeg("T3_SL_4", tTrailA, slA,     tTrailB, slB,     clrGold, 2);
   DrawSeg("T3_SL_5", tTrailB, slB,     tTrailC, slC,     clrGold, 2);
   DrawSeg("T3_SL_6", tTrailC, slC,     tPeak,   trailSL, clrLime, 2);
   DrawSeg("T3_SL_7", tPeak,   trailSL, tExit,   trailSL, clrLime, 2);

   // Labels on chart
   DrawTextLabel("T3_LBL_ENT",  tEntry, entryPx - 4.0, clrDodgerBlue, "BUY 0.01 @ 4729.86");
   DrawTextLabel("T3_LBL_MAE",  tMAE,   maePx - 4.0,   clrTomato,     "MAE 4715.07 (-$14.84)");
   DrawTextLabel("T3_LBL_BE",   tBE,    4758.48 + 3.0, clrAqua,       "1R BE 4758.48");
   DrawTextLabel("T3_LBL_PEAK", tPeak,  peakPx + 4.0,  clrGold,       "Peak 4888.07 (+$158)");
   DrawTextLabel("T3_LBL_EXIT", tExit,  exitPx - 5.0,  clrLime,       "Exit 4852.44 (+$122.53)");

   int shift = iBarShift(_Symbol, _Period, tEntry, true);
   datetime oldestBar = iTime(_Symbol, _Period, Bars(_Symbol, _Period) - 1);
   if(shift >= 0)
   {
      ChartSetInteger(0, CHART_AUTOSCROLL, false);
      ChartNavigate(0, CHART_END, -(shift > 20 ? shift - 20 : 0));
      Print("Trade #3 drawn cleanly! Entry bar shift = ", shift);
   }
   else
   {
      Print("Trade #3 objects drawn, but ", EnumToString(_Period), " history only goes back to ", TimeToString(oldestBar), ". Switch chart to H1/H4 or increase Max bars in chart.");
   }
   ChartRedraw(0);
}
