/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : STM32F411 Dual-Axis Solar Tracker - Ana Uygulama
  *                   Asama 1-6: USB CDC + LED + EXTI + TIM3 (50Hz/Timeout) + ADC1 DMA
  ******************************************************************************
  */
/* USER CODE END Header */
/* Includes ------------------------------------------------------------------*/
#include "main.h"
#include "adc.h"
#include "dma.h"
#include "i2c.h"
#include "tim.h"
#include "usb_device.h"
#include "gpio.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */
#include "usbd_cdc_if.h"
#include <string.h>
#include <stdio.h>
#include "mpu6050.h"
#include "protocol.h"
/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */

/* Sistemin 4 temel calisma modu (STOP her zaman en yuksek onceliklidir) */
typedef enum {
  MODE_AUTO          = 0,  /* 4x LDR ile otomatik isik takibi */
  MODE_LOCAL_MANUAL  = 1,  /* Fiziksel joystick ile yerel kontrol */
  MODE_REMOTE_MANUAL = 2,  /* Python GUI uzerinden uzaktan kontrol */
  MODE_STOP          = 3   /* Yazilimsal durdurma (buton veya timeout) */
} SystemMode_t;

/* Live Expressions'ta tek agac altinda izlenecek global sistem yapisi */
typedef struct {
  /* Calisma durumu ve bayraklar */
  SystemMode_t mode;
  uint8_t      flags;           /* Bit0: LowLight, Bit1: CommTimeout, Bit2: EstopHeld */

  /* Filtrelenmis 12-bit ADC sensor degerleri (0 - 4095) */
  uint16_t     ldr_tl;          /* Rank 1: PA6 (ADC1_IN6) - Sol ust LDR */
  uint16_t     ldr_tr;          /* Rank 2: PA1 (ADC1_IN1) - Sag ust LDR */
  uint16_t     ldr_bl;          /* Rank 3: PA2 (ADC1_IN2) - Sol alt LDR */
  uint16_t     ldr_br;          /* Rank 4: PA3 (ADC1_IN3) - Sag alt LDR */
  uint16_t     joy_x;           /* Rank 5: PA4 (ADC1_IN4) - Joystick X */
  uint16_t     joy_y;           /* Rank 6: PA5 (ADC1_IN5) - Joystick Y */

  /* Servo hedefleri ve MPU6050 olcumleri (sonraki asamalarda dolacak) */
  int16_t      error_x;         /* Normalize yatay hata (% * 100) */
  int16_t      error_y;         /* Normalize dikey hata (% * 100) */
  uint8_t      pan_target;      /* Pan servo hedef acisi (deg) */
  uint8_t      tilt_target;     /* Tilt servo hedef acisi (deg) */
  int16_t      mpu_pitch;       /* MPU6050 olculen Pitch (deg * 10) */
  int16_t      mpu_roll;        /* MPU6050 olculen Roll (deg * 10) */

  /* Donanimsal zamanlama ve kesme dogrulama sayaclari */
  uint32_t     tim3_ticks;      /* 50 Hz (20 ms) TIM3 kesme sayaci */
  uint32_t     adc_count;       /* 50 Hz ADC+DMA tamamlanma sayaci */
  uint32_t     ctrl_count;      /* 10 Hz (100 ms) kontrol gorev sayaci */
  uint32_t     timeout_count;   /* Master 1000 ms zaman asimi sayaci */
  uint32_t     stop_btn_count;  /* PB10 STOP buton basim sayaci */
  uint32_t     mode_btn_count;  /* PB12 MODE buton basim sayaci */
} SystemState_t;
/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */
#define ADC_CH_COUNT          6U     /* 4 LDR + 2 Joystick = 6 kanal */
#define TIM3_CTRL_DIVIDER     5U     /* 5 * 20 ms = 100 ms (10 Hz kontrol) */
#define MASTER_TIMEOUT_TICKS  50U    /* 50 * 20 ms = 1000 ms (haberlesme timeout) */
#define BTN_DEBOUNCE_MS       50U    /* Yazilimsal buton debounce suresi */
#define EMA_ALPHA             0.20f  /* Ustel ortalama filtresi katsayisi */

/* Servo aci sinirlari ve PWM darbe genislikleri (1 tick = 1 us) */
#define PAN_MIN_DEG           20U
#define PAN_MAX_DEG           160U
#define TILT_MIN_DEG          20U
#define TILT_MAX_DEG          160U
#define SERVO_MIN_US          1000U  /* SG90 gelince gerekirse 500 yapilacak */
#define SERVO_MAX_US          2000U  /* SG90 gelince gerekirse 2400 yapilacak */

/* Otomatik takip histerezis, dusuk isik ve yon sabitleri */
#define LIGHT_LOW_ENTER       300U    /* Bu ortalamanin altinda AUTO durur */
#define LIGHT_LOW_EXIT        450U    /* Bu ortalamanin ustunde AUTO devam eder */
#define PAN_DIR               1       /* Mekanikte ters donerse -1 yap */
#define TILT_DIR              1       /* Mekanikte ters donerse -1 yap */

/* Joystick deadzone ve hiz esikleri (12-bit ADC: 0-4095, merkez ~2048) */
#define JOY_FAST_HIGH         3500U
#define JOY_SLOW_HIGH         2500U
#define JOY_SLOW_LOW          1500U
#define JOY_FAST_LOW          500U
/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */

/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/

/* USER CODE BEGIN PV */


/* Live Expressions'a SADECE "g_sys" yazarak tum sistemi izleyebilirsin */
volatile SystemState_t g_sys = {
  .mode        = MODE_AUTO,
  .pan_target  = 90,
  .tilt_target = 90
};

/* DMA2 Stream 0 tarafindan donanimsal olarak doldurulan 6 kanalli ADC tamponu */
volatile uint16_t adc_dma_buf[ADC_CH_COUNT] = {0};

/* EMA filtresi icin kayan noktali gecmis degerler */
static float   adc_filt[ADC_CH_COUNT] = {0.0f};
static uint8_t adc_filt_init          = 0;

/* Kesmelerden ana donguye haber veren bayraklar (ISR icinde uzun islem yok!) */
volatile uint8_t  stop_irq_flag      = 0;
volatile uint8_t  mode_irq_flag      = 0;
volatile uint8_t  adc_ready_flag     = 0;
volatile uint8_t  imu_task_flag      = 0;
volatile uint8_t  control_task_flag  = 0;
volatile uint8_t  comm_timeout_flag  = 0;

/* Master baglanti ve TIM3 bolucu degiskenleri */
volatile uint8_t  master_connected   = 0;
volatile uint16_t master_timeout_cnt = 0;
volatile uint8_t  tim3_ctrl_div_cnt  = 0;

/* Non-blocking buton debounce zaman damgalari */
static uint32_t last_stop_tick = 0;
static uint32_t last_mode_tick = 0;

/* MPU6050 I2C surucu yapisi */
MPU6050_t g_mpu;

/* Python SET_THRESHOLD komutuyla canli guncellenebilen histerezis esikleri */
volatile float g_hyst_start = 0.07f;  /* %7 uzerinde hareket baslat */
volatile float g_hyst_stop  = 0.04f;  /* %4 altinda hareketi durdur */

/* Eksen histerezis ve dusuk isik durumlari */
static uint8_t pan_moving  = 0;
static uint8_t tilt_moving = 0;
static uint8_t low_light   = 0;

/* USER CODE END PV */

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
/* USER CODE BEGIN PFP */

static void Update_Mode_LEDs(void);
static void Process_Buttons(void);
static void Process_ADC_Data(void);
static void Servo_SetAngle(uint32_t channel, uint8_t angle);
static void Update_Servos(void);
static void Run_Control_Task(void);

/* USER CODE END PFP */

/* Private user code ---------------------------------------------------------*/
/* USER CODE BEGIN 0 */

/* USER CODE END 0 */

int main(void)
{
  /* USER CODE BEGIN 1 */

  /* USER CODE END 1 */

  HAL_Init();

  /* USER CODE BEGIN Init */

  /* USER CODE END Init */

  SystemClock_Config();

  /* USER CODE BEGIN SysInit */

  /* USER CODE END SysInit */

  MX_GPIO_Init();
  MX_DMA_Init();
  MX_ADC1_Init();
  MX_I2C1_Init();
  MX_TIM3_Init();
  MX_TIM4_Init();
  MX_USB_DEVICE_Init();
  /* USER CODE BEGIN 2 */
  /* Baslangic LED durumunu ayarla (AUTO -> Yesil LED yanik) */
  Update_Mode_LEDs();

  /* 1) Once ADC1 + DMA'yi baslat (TIM3 TRGO geldiginde hazir beklesin) */
  HAL_ADC_Start_DMA(&hadc1, (uint32_t *)adc_dma_buf, ADC_CH_COUNT);

  /* 2) Ardindan TIM3'u 50 Hz (20 ms) kesmeli + TRGO modunda baslat */
  HAL_TIM_Base_Start_IT(&htim3);
  /* TIM4 CH1 (PB6 Pan) ve CH2 (PB7 Tilt) donanimsal 50 Hz PWM cikisini baslat */
  HAL_TIM_PWM_Start(&htim4, TIM_CHANNEL_1);
  HAL_TIM_PWM_Start(&htim4, TIM_CHANNEL_2);
  Update_Servos(); /* Baslangicta iki servoyu 90 derece merkez konumuna al */

  /* MPU6050 baslat (bagli degilse g_mpu.present = 0 olur, sistemi kilitlemez) */
  MPU6050_Init(&hi2c1, &g_mpu);
  /* USER CODE END 2 */

  /* Infinite loop (HAL_Delay KESINLIKLE YOK - tamamen non-blocking super loop) */
  /* USER CODE BEGIN WHILE */

  while (1)
  {
    /* 1. EXTI buton olaylarini debounce ile isle */
    Process_Buttons();

    /* 2. Master haberlesme zaman asimi (1000 ms): Bit1 bayragini yak;
     *    yalnizca REMOTE modunda guvenli STOP'a gec (AUTO/LOCAL bagimsiz surer) */
    if (comm_timeout_flag)
    {
      comm_timeout_flag = 0;
      g_sys.timeout_count++;
      g_sys.flags |= (1U << 1);  /* Bit1: CommTimeout bayragini yak */
      if (g_sys.mode == MODE_REMOTE_MANUAL)
      {
        g_sys.mode = MODE_STOP;
        Update_Mode_LEDs();
      }
    }

    /* 3. Yeni ADC+DMA olcumu hazirsa (50 Hz) filtrele ve g_sys'ye yaz */
    if (adc_ready_flag)
    {
      adc_ready_flag = 0;
      Process_ADC_Data();
    }

    /* 3b. 50 Hz (20 ms) MPU6050 kesmeli I2C okumasi baslat */
    if (imu_task_flag)
    {
      imu_task_flag = 0;
      MPU6050_StartRead_IT(&hi2c1, &g_mpu);
    }

    /* 3c. I2C kesmesi tamamlandiysa Pitch/Roll hesapla ve g_sys'ye yaz */
    if (g_mpu.data_ready)
    {
      g_mpu.data_ready = 0;
      MPU6050_ProcessData(&g_mpu);
      g_sys.mpu_pitch = (int16_t)(g_mpu.pitch_deg * 10.0f);
      g_sys.mpu_roll  = (int16_t)(g_mpu.roll_deg  * 10.0f);
    }

    /* 4. 10 Hz (100 ms) kontrol dongusu: AUTO / LOCAL / REMOTE / STOP */
    if (control_task_flag)
    {
      control_task_flag = 0;
      g_sys.ctrl_count++;
      Run_Control_Task();
    }

    /* 5. Ring Buffer'dan binary Master komutlarini coz ve yanitla */
    Proto_Process();
    /* USER CODE END WHILE */

    /* USER CODE BEGIN 3 */
  }
  /* USER CODE END 3 */
}

void SystemClock_Config(void)
{
  RCC_OscInitTypeDef RCC_OscInitStruct = {0};
  RCC_ClkInitTypeDef RCC_ClkInitStruct = {0};

  __HAL_RCC_PWR_CLK_ENABLE();
  __HAL_PWR_VOLTAGESCALING_CONFIG(PWR_REGULATOR_VOLTAGE_SCALE1);

  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSE;
  RCC_OscInitStruct.HSEState = RCC_HSE_ON;
  RCC_OscInitStruct.PLL.PLLState = RCC_PLL_ON;
  RCC_OscInitStruct.PLL.PLLSource = RCC_PLLSOURCE_HSE;
  RCC_OscInitStruct.PLL.PLLM = 25;
  RCC_OscInitStruct.PLL.PLLN = 192;
  RCC_OscInitStruct.PLL.PLLP = RCC_PLLP_DIV2;
  RCC_OscInitStruct.PLL.PLLQ = 4;
  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)
  {
    Error_Handler();
  }

  RCC_ClkInitStruct.ClockType = RCC_CLOCKTYPE_HCLK|RCC_CLOCKTYPE_SYSCLK
                              |RCC_CLOCKTYPE_PCLK1|RCC_CLOCKTYPE_PCLK2;
  RCC_ClkInitStruct.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
  RCC_ClkInitStruct.AHBCLKDivider = RCC_SYSCLK_DIV1;
  RCC_ClkInitStruct.APB1CLKDivider = RCC_HCLK_DIV2;
  RCC_ClkInitStruct.APB2CLKDivider = RCC_HCLK_DIV1;

  if (HAL_RCC_ClockConfig(&RCC_ClkInitStruct, FLASH_LATENCY_3) != HAL_OK)
  {
    Error_Handler();
  }
}

/* USER CODE BEGIN 4 */

/* Verilen aciyi (20-160 deg) mikrosaniye PWM darbesine cevirip TIM4 CCR'ye yazar */
static void Servo_SetAngle(uint32_t channel, uint8_t angle)
{
  uint32_t pulse = SERVO_MIN_US +
                   ((uint32_t)angle * (SERVO_MAX_US - SERVO_MIN_US)) / 180U;
  __HAL_TIM_SET_COMPARE(&htim4, channel, pulse);
}

/* Pan ve Tilt hedef acilarini mekanik sinirlar icinde tutar ve PWM'leri gunceller */
static void Update_Servos(void)
{
  if (g_sys.pan_target  < PAN_MIN_DEG)  g_sys.pan_target  = PAN_MIN_DEG;
  if (g_sys.pan_target  > PAN_MAX_DEG)  g_sys.pan_target  = PAN_MAX_DEG;
  if (g_sys.tilt_target < TILT_MIN_DEG) g_sys.tilt_target = TILT_MIN_DEG;
  if (g_sys.tilt_target > TILT_MAX_DEG) g_sys.tilt_target = TILT_MAX_DEG;

  Servo_SetAngle(TIM_CHANNEL_1, g_sys.pan_target);   /* PB6 - Pan */
  Servo_SetAngle(TIM_CHANNEL_2, g_sys.tilt_target);  /* PB7 - Tilt */
}

/* 10 Hz (100 ms) ana kontrol dongusu: isik hatasi, dusuk isik, AUTO ve LOCAL */
static void Run_Control_Task(void)
{
  /* 1) Her modda 4 LDR uzerinden ortalama isik ve normalize hata hesapla */
  float tl = (float)g_sys.ldr_tl;
  float tr = (float)g_sys.ldr_tr;
  float bl = (float)g_sys.ldr_bl;
  float br = (float)g_sys.ldr_br;

  float left   = 0.5f * (tl + bl);
  float right  = 0.5f * (tr + br);
  float top    = 0.5f * (tl + tr);
  float bottom = 0.5f * (bl + br);
  float avg    = 0.25f * (tl + tr + bl + br);

  float ex = (right - left) / (right + left + 1.0f);   /* -1.0 .. +1.0 */
  float ey = (top - bottom) / (top + bottom + 1.0f);   /* -1.0 .. +1.0 */

  /* Telemetri icin % * 10 formatinda kaydet (orn. %12.5 -> 125) */
  g_sys.error_x = (int16_t)(ex * 1000.0f);
  g_sys.error_y = (int16_t)(ey * 1000.0f);

  /* 2) Dusuk isik korumasi (histerezisli: <300 dur, >450 devam et) */
  if (!low_light && avg < (float)LIGHT_LOW_ENTER)
  {
    low_light = 1;
    g_sys.flags |= (1U << 0);   /* Bit0: LowLight */
  }
  else if (low_light && avg > (float)LIGHT_LOW_EXIT)
  {
    low_light = 0;
    g_sys.flags &= ~(1U << 0);
  }

  /* Fiziksel STOP butonu basili mi? (Bit2: EstopHeld) */
  if (HAL_GPIO_ReadPin(BTN_STOP_GPIO_Port, BTN_STOP_Pin) == GPIO_PIN_RESET)
    g_sys.flags |= (1U << 2);
  else
    g_sys.flags &= ~(1U << 2);

  /* 3) STOP modunda servo hedefleri kesinlikle guncellenmez */
  if (g_sys.mode == MODE_STOP)
  {
    pan_moving  = 0;
    tilt_moving = 0;
    return;
  }

  int16_t pan  = (int16_t)g_sys.pan_target;
  int16_t tilt = (int16_t)g_sys.tilt_target;

  if (g_sys.mode == MODE_AUTO)
  {
    /* AUTO modunda dusuk isik varsa servolar mevcut konumu korur */
    if (!low_light)
    {
      float abs_ex = (ex >= 0.0f) ? ex : -ex;
      float abs_ey = (ey >= 0.0f) ? ey : -ey;

      /* Yatay eksen (Pan) histerezis */
      if (!pan_moving && abs_ex > g_hyst_start)      pan_moving = 1;
      else if (pan_moving && abs_ex < g_hyst_stop)   pan_moving = 0;

      if (pan_moving)
      {
        int16_t step = (abs_ex > 0.25f) ? 2 : 1;
        pan += (ex > 0.0f) ? (PAN_DIR * step) : (-PAN_DIR * step);
      }

      /* Dikey eksen (Tilt) histerezis */
      if (!tilt_moving && abs_ey > g_hyst_start)     tilt_moving = 1;
      else if (tilt_moving && abs_ey < g_hyst_stop)  tilt_moving = 0;

      if (tilt_moving)
      {
        int16_t step = (abs_ey > 0.25f) ? 2 : 1;
        tilt += (ey > 0.0f) ? (TILT_DIR * step) : (-TILT_DIR * step);
      }
    }
  }
  else if (g_sys.mode == MODE_LOCAL_MANUAL)
  {
    /* Yerel joystick kontrolu (dusuk isik manuel kontrolu engellemez) */
    uint16_t jx = g_sys.joy_x;
    uint16_t jy = g_sys.joy_y;

    if      (jx > JOY_FAST_HIGH) pan  += 2 * PAN_DIR;
    else if (jx > JOY_SLOW_HIGH) pan  += 1 * PAN_DIR;
    else if (jx < JOY_FAST_LOW)  pan  -= 2 * PAN_DIR;
    else if (jx < JOY_SLOW_LOW)  pan  -= 1 * PAN_DIR;

    if      (jy > JOY_FAST_HIGH) tilt += 2 * TILT_DIR;
    else if (jy > JOY_SLOW_HIGH) tilt += 1 * TILT_DIR;
    else if (jy < JOY_FAST_LOW)  tilt -= 2 * TILT_DIR;
    else if (jy < JOY_SLOW_LOW)  tilt -= 1 * TILT_DIR;
  }
  /* MODE_REMOTE_MANUAL: pan/tilt sadece Python SET_ANGLE ile degisir */

  /* Mekanik aci sinirlama ve TIM4 PWM guncelleme */
  if (pan  < (int16_t)PAN_MIN_DEG)  pan  = (int16_t)PAN_MIN_DEG;
  if (pan  > (int16_t)PAN_MAX_DEG)  pan  = (int16_t)PAN_MAX_DEG;
  if (tilt < (int16_t)TILT_MIN_DEG) tilt = (int16_t)TILT_MIN_DEG;
  if (tilt > (int16_t)TILT_MAX_DEG) tilt = (int16_t)TILT_MAX_DEG;

  g_sys.pan_target  = (uint8_t)pan;
  g_sys.tilt_target = (uint8_t)tilt;
  Update_Servos();
}

/* Aktif moda gore 3 durum LED'ini gunceller (PB13:Kirmizi, PB14:Yesil, PB15:Mavi) */
static void Update_Mode_LEDs(void)
{
  HAL_GPIO_WritePin(LED_RED_GPIO_Port,   LED_RED_Pin,
                    (g_sys.mode == MODE_STOP) ? GPIO_PIN_SET : GPIO_PIN_RESET);
  HAL_GPIO_WritePin(LED_GREEN_GPIO_Port, LED_GREEN_Pin,
                    (g_sys.mode == MODE_AUTO) ? GPIO_PIN_SET : GPIO_PIN_RESET);
  HAL_GPIO_WritePin(LED_BLUE_GPIO_Port,  LED_BLUE_Pin,
                    (g_sys.mode == MODE_LOCAL_MANUAL || g_sys.mode == MODE_REMOTE_MANUAL)
                    ? GPIO_PIN_SET : GPIO_PIN_RESET);
}

/* EXTI kesmelerinden gelen buton bayraklarini 50 ms debounce ile isler */
static void Process_Buttons(void)
{
  uint32_t now = HAL_GetTick();

  /* 1) STOP butonu (PB10): Her zaman en yuksek oncelikli */
  if (stop_irq_flag)
  {
    stop_irq_flag = 0;
    if ((now - last_stop_tick) >= BTN_DEBOUNCE_MS)
    {
      if (HAL_GPIO_ReadPin(BTN_STOP_GPIO_Port, BTN_STOP_Pin) == GPIO_PIN_RESET)
      {
        last_stop_tick = now;
        g_sys.stop_btn_count++;
        g_sys.mode = MODE_STOP;
        Update_Mode_LEDs();
      }
    }
  }

  /* 2) MODE butonu (PB12): Sadece STOP disindaki modlarda gecis yapar */
  if (mode_irq_flag)
  {
    mode_irq_flag = 0;
    if ((now - last_mode_tick) >= BTN_DEBOUNCE_MS)
    {
      if (HAL_GPIO_ReadPin(BTN_MODE_GPIO_Port, BTN_MODE_Pin) == GPIO_PIN_RESET)
      {
        last_mode_tick = now;
        g_sys.mode_btn_count++;
        if (g_sys.mode == MODE_AUTO)
        {
          g_sys.mode = MODE_LOCAL_MANUAL;
          Update_Mode_LEDs();
        }
        else if (g_sys.mode == MODE_LOCAL_MANUAL || g_sys.mode == MODE_REMOTE_MANUAL)
        {
          g_sys.mode = MODE_AUTO;
          Update_Mode_LEDs();
        }
      }
    }
  }
}

/* 6 kanalli DMA tamponunu okur, EMA filtresi uygular ve g_sys'yi gunceller */
static void Process_ADC_Data(void)
{
  uint16_t raw[ADC_CH_COUNT];

  /* DMA tamponundan anlik kopya al (yeni DMA yazimiyla karismasin) */
  for (uint8_t i = 0; i < ADC_CH_COUNT; i++)
  {
    raw[i] = adc_dma_buf[i];
  }

  /* Ilk olcumde filtreyi dogrudan ham degere esitle (sifirdan tirmanmasin) */
  if (!adc_filt_init)
  {
    for (uint8_t i = 0; i < ADC_CH_COUNT; i++)
    {
      adc_filt[i] = (float)raw[i];
    }
    adc_filt_init = 1;
  }
  else
  {
    for (uint8_t i = 0; i < ADC_CH_COUNT; i++)
    {
      adc_filt[i] = (1.0f - EMA_ALPHA) * adc_filt[i] + EMA_ALPHA * (float)raw[i];
    }
  }

  /* Rank siralamasina gore g_sys alanlarini doldur: PA6, PA1, PA2, PA3, PA4, PA5 */
  g_sys.ldr_tl = (uint16_t)(adc_filt[0] + 0.5f);
  g_sys.ldr_tr = (uint16_t)(adc_filt[1] + 0.5f);
  g_sys.ldr_bl = (uint16_t)(adc_filt[2] + 0.5f);
  g_sys.ldr_br = (uint16_t)(adc_filt[3] + 0.5f);
  g_sys.joy_x  = (uint16_t)(adc_filt[4] + 0.5f);
  g_sys.joy_y  = (uint16_t)(adc_filt[5] + 0.5f);
  g_sys.adc_count++;
}


/* Binary Master komutlarini isler ve 24-byte telemetri / ACK yaniti uretir */
void App_HandleCommand(uint8_t cmd, uint8_t seq,
                       const uint8_t *data, uint8_t len,
                       uint8_t *resp_cmd, uint8_t *resp_data,
                       uint8_t *resp_len)
{
  (void)seq;
  /* Gecerli CRC'li paket geldi -> 1000 ms Master timeout sayacini sifirla */
  master_timeout_cnt = 0;
  master_connected   = 1;
  if (g_sys.mode != MODE_STOP)
  {
    g_sys.flags &= ~(1U << 1); /* AUTO/LOCAL modda baglanti donunce uyari bayragini temizle */
  }

  *resp_cmd = (uint8_t)(cmd | RESP_FLAG);
  *resp_len = 0;

  switch (cmd)
  {
    case CMD_PING:
      break; /* Bos ACK (0x81) doner */

    case CMD_GET_TELEMETRY:
    {
      /* Tam 24 byte: <BB6H2h2B2h (Little-Endian) */
      uint8_t flags = g_sys.flags;
      if (g_mpu.present) flags |=  (1U << 3);
      else               flags &= ~(1U << 3);

      uint8_t *p = resp_data;
      *p++ = (uint8_t)g_sys.mode;
      *p++ = flags;
      uint16_t u16s[6] = { g_sys.ldr_tl, g_sys.ldr_tr, g_sys.ldr_bl,
                           g_sys.ldr_br, g_sys.joy_x,  g_sys.joy_y };
      memcpy(p, u16s, 12); p += 12;
      int16_t errs[2]  = { g_sys.error_x, g_sys.error_y };
      memcpy(p, errs, 4);  p += 4;
      *p++ = g_sys.pan_target;
      *p++ = g_sys.tilt_target;
      int16_t mpus[2]  = { g_sys.mpu_pitch, g_sys.mpu_roll };
      memcpy(p, mpus, 4);  p += 4;
      *resp_len = TELEMETRY_PAYLOAD_LEN; /* 24 byte */
      break;
    }

    case CMD_SET_MODE:
      if (len == 1U && data[0] <= 2U && g_sys.mode != MODE_STOP)
      {
        g_sys.mode = (SystemMode_t)data[0];
        Update_Mode_LEDs();
      }
      else
      {
        *resp_cmd = RESP_NACK;
      }
      break;

    case CMD_SET_ANGLE:
      if (len == 2U && g_sys.mode == MODE_REMOTE_MANUAL &&
          data[0] >= PAN_MIN_DEG  && data[0] <= PAN_MAX_DEG &&
          data[1] >= TILT_MIN_DEG && data[1] <= TILT_MAX_DEG)
      {
        g_sys.pan_target  = data[0];
        g_sys.tilt_target = data[1];
        Update_Servos();
      }
      else
      {
        *resp_cmd = RESP_NACK;
      }
      break;

    case CMD_STOP:
      g_sys.mode = MODE_STOP;
      Update_Mode_LEDs();
      break;

    case CMD_RESUME:
      if (HAL_GPIO_ReadPin(BTN_STOP_GPIO_Port, BTN_STOP_Pin) == GPIO_PIN_SET)
      {
        g_sys.flags &= ~(1U << 1); /* Timeout bayragini temizle */
        g_sys.mode   = MODE_AUTO;
        Update_Mode_LEDs();
      }
      else
      {
        *resp_cmd = RESP_NACK; /* Fiziksel buton basili -> reddet */
      }
      break;

    case CMD_SET_THRESHOLD:
      if (len == 2U && data[0] >= 2U && data[0] <= 30U &&
          data[1] >= 1U && data[1] < data[0])
      {
        g_hyst_start = (float)data[0] / 100.0f;
        g_hyst_stop  = (float)data[1] / 100.0f;
      }
      else
      {
        *resp_cmd = RESP_NACK;
      }
      break;

    default:
      *resp_cmd = RESP_NACK;
      break;
  }
}

/* ==================== DONANIMSAL KESME CALLBACK'LERI ==================== */

/* EXTI15_10 Kesmesi (Priority 2): Sadece bayrak set eder */
void HAL_GPIO_EXTI_Callback(uint16_t GPIO_Pin)
{
  if (GPIO_Pin == BTN_STOP_Pin)
  {
    stop_irq_flag = 1;
  }
  else if (GPIO_Pin == BTN_MODE_Pin)
  {
    mode_irq_flag = 1;
  }
}

/* DMA2 Stream 0 -> ADC1 Tarama Bitti Kesmesi (Priority 4, 50 Hz) */
void HAL_ADC_ConvCpltCallback(ADC_HandleTypeDef *hadc)
{
  if (hadc->Instance == ADC1)
  {
    adc_ready_flag = 1;
  }
}

/* TIM3 Periyodik Kesmesi (Priority 5, 50 Hz = 20 ms) */
void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim)
{
  if (htim->Instance == TIM3)
  {
    g_sys.tim3_ticks++;
    imu_task_flag = 1; /* 50 Hz MPU6050 okuma tetigi */

    /* Her 5 tick'te bir (100 ms = 10 Hz) kontrol dongusu tetigi */
    tim3_ctrl_div_cnt++;
    if (tim3_ctrl_div_cnt >= TIM3_CTRL_DIVIDER)
    {
      tim3_ctrl_div_cnt = 0;
      control_task_flag = 1;
    }

    /* Master 1000 ms haberlesme timeout denetimi */
    if (master_connected && (g_sys.mode != MODE_STOP))
    {
      master_timeout_cnt++;
      if (master_timeout_cnt >= MASTER_TIMEOUT_TICKS)
      {
        master_timeout_cnt = 0;
        master_connected   = 0;
        comm_timeout_flag  = 1;
      }
    }
  }
}

/* I2C1 Bellek Okuma Tamamlandi Kesmesi (Priority 6) */
void HAL_I2C_MemRxCpltCallback(I2C_HandleTypeDef *hi2c)
{
  if (hi2c->Instance == I2C1)
  {
    g_mpu.busy       = 0;
    g_mpu.data_ready = 1;
  }
}

/* I2C1 Hata Kesmesi (Priority 6): Hatti serbest birak */
void HAL_I2C_ErrorCallback(I2C_HandleTypeDef *hi2c)
{
  if (hi2c->Instance == I2C1)
  {
    g_mpu.busy = 0;
    g_mpu.err_count++;
  }
}
/* USER CODE END 4 */

void Error_Handler(void)
{
  /* USER CODE BEGIN Error_Handler_Debug */
  __disable_irq();
  while (1)
  {
  }
  /* USER CODE END Error_Handler_Debug */
}
#ifdef USE_FULL_ASSERT
void assert_failed(uint8_t *file, uint32_t line)
{
  /* USER CODE BEGIN 6 */
  /* USER CODE END 6 */
}
#endif /* USE_FULL_ASSERT */
