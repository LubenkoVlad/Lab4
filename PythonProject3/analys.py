import pandas as pd
import matplotlib.pyplot as plt
from scipy import stats



# 1. Загрузка данных
df = pd.read_csv("titanic.csv")  # локальный файл

# 2. Подготовка данных
df['Age'].fillna(df['Age'].median(), inplace=True)
df['Embarked'].fillna(df['Embarked'].mode()[0], inplace=True)
df_clean = df[['Survived', 'Pclass', 'Sex', 'Age', 'SibSp', 'Parch', 'Fare', 'Embarked']].copy()
df_clean['Sex'] = df_clean['Sex'].map({'male': 0, 'female': 1})
df_clean['FamilySize'] = df_clean['SibSp'] + df_clean['Parch'] + 1

# 3. Визуализация
plt.figure(figsize=(14, 10))

plt.subplot(2, 3, 1)
df.groupby('Sex')['Survived'].mean().plot(kind='bar', color=['lightcoral', 'lightblue'])
plt.title('Выживаемость по полу')
plt.ylabel('Доля выживших')

plt.subplot(2, 3, 2)
df.groupby('Pclass')['Survived'].mean().plot(kind='bar', color='goldenrod')
plt.title('Выживаемость по классу')
plt.ylabel('Доля выживших')

plt.subplot(2, 3, 3)
plt.hist(df['Age'].dropna(), bins=20, color='green', alpha=0.7)
plt.title('Распределение возраста')
plt.xlabel('Возраст')

plt.subplot(2, 3, 4)
df.boxplot(column='Fare', by='Survived', ax=plt.gca())
plt.title('Цена билета vs выживаемость')
plt.suptitle('')

plt.subplot(2, 3, 5)
family_survival = df_clean.groupby('FamilySize')['Survived'].mean()
plt.plot(family_survival.index, family_survival.values, marker='o', color='purple')
plt.title('Выживаемость vs размер семьи')
plt.xlabel('Размер семьи')
plt.ylabel('Доля выживших')
plt.grid(True)

plt.subplot(2, 3, 6)
df.groupby('Embarked')['Survived'].mean().plot(kind='bar', color='teal')
plt.title('Выживаемость по порту посадки')
plt.ylabel('Доля выживших')

plt.tight_layout()
plt.show()

# 4. Проверка гипотезы: "Цена билета у выживших выше"
fare_survived = df[df['Survived'] == 1]['Fare']
fare_not_survived = df[df['Survived'] == 0]['Fare']

t_stat, p_value = stats.ttest_ind(fare_survived, fare_not_survived, equal_var=False, alternative='greater')

print(f"\n📊 Результаты t-теста:")
print(f"t-статистика: {t_stat:.4f}")
print(f"p-значение: {p_value:.6f}")

alpha = 0.05
if p_value < alpha:
    print("✅ Отклоняем нулевую гипотезу: цена билета у выживших значимо выше.")
else:
    print("❌ Нет оснований отклонять нулевую гипотезу.")
