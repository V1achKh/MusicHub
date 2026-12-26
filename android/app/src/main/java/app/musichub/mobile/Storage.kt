package app.musichub.mobile

import android.content.Context
import androidx.room.*
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase
import java.io.File
import java.security.MessageDigest
import kotlinx.coroutines.flow.Flow

@Entity data class Cached(@PrimaryKey val name:String,val json:String)
@Entity data class SavedTrack(@PrimaryKey val id:String,val title:String,val artist:String,val album:String,val bytes:Long)
@Entity data class Pending(@PrimaryKey val key:String,val path:String,val json:String,val method:String,val at:Long)
@Entity(primaryKeys=["key","at"]) data class Rejected(val key:String,val at:Long,val path:String,val json:String,val method:String,val status:Int)
@Dao interface HubDao {
    @Query("SELECT * FROM Cached WHERE name=:name") suspend fun get(name:String):Cached?
    @Insert(onConflict=OnConflictStrategy.REPLACE) suspend fun cache(page:Cached)
    @Query("DELETE FROM Cached WHERE name IN (SELECT name FROM Cached ORDER BY rowid DESC LIMIT -1 OFFSET 64)") suspend fun trim()
    @Query("SELECT * FROM SavedTrack ORDER BY artist,title") fun saved(): Flow<List<SavedTrack>>
    @Insert(onConflict=OnConflictStrategy.REPLACE) suspend fun save(track:SavedTrack)
    @Query("DELETE FROM SavedTrack WHERE id=:id") suspend fun remove(id:String)
    @Query("SELECT COALESCE(SUM(bytes),0) FROM SavedTrack") suspend fun space():Long
    @Insert(onConflict=OnConflictStrategy.REPLACE) suspend fun enqueue(p:Pending)
    @Query("SELECT * FROM Pending ORDER BY at,key LIMIT 100") suspend fun first():List<Pending>
    @Query("DELETE FROM Pending WHERE `key`=:key AND at=:at AND json=:json") suspend fun done(key:String,at:Long,json:String):Int
    @Insert(onConflict=OnConflictStrategy.REPLACE) suspend fun reject(row:Rejected)
    @Query("DELETE FROM Rejected WHERE rowid IN (SELECT rowid FROM Rejected ORDER BY at DESC,rowid DESC LIMIT -1 OFFSET 100)") suspend fun trimRejected()
    @Query("SELECT COUNT(*) FROM Rejected") fun rejectedCount():Flow<Int>
    @Transaction suspend fun rejectPending(row:Pending,status:Int) {
        if(done(row.key,row.at,row.json)>0){
            reject(Rejected(row.key,row.at,row.path,row.json,row.method,status))
            trimRejected()
        }
    }
    @Query("DELETE FROM Pending WHERE method='POST' AND path='/v1/me/playback/events'") suspend fun purgePendingHistory()
    @Query("DELETE FROM Rejected WHERE method='POST' AND path='/v1/me/playback/events'") suspend fun purgeRejectedHistory()
    @Transaction suspend fun purgeHistory(){ purgePendingHistory();purgeRejectedHistory() }
}
@Database(entities=[Cached::class,SavedTrack::class,Pending::class,Rejected::class],version=2,exportSchema=false)
abstract class HubDB:RoomDatabase() {
    abstract fun dao():HubDao
    companion object {
        @Volatile private var instance:HubDB?=null
        private val addRejected=object:Migration(1,2){
            override fun migrate(db:SupportSQLiteDatabase){
                db.execSQL("CREATE TABLE IF NOT EXISTS Rejected (`key` TEXT NOT NULL, at INTEGER NOT NULL, path TEXT NOT NULL, json TEXT NOT NULL, method TEXT NOT NULL, status INTEGER NOT NULL, PRIMARY KEY(`key`,at))")
            }
        }
        fun get(ctx:Context):HubDB = instance ?: synchronized(this) {
            instance ?: Room.databaseBuilder(ctx.applicationContext,HubDB::class.java,"music-hub").addMigrations(addRejected).build().also{instance=it}
        }
    }
}
fun privateAudio(ctx:Context,id:String):File {
    val hex=MessageDigest.getInstance("SHA-256").digest(id.toByteArray()).joinToString(""){"%02x".format(it)}
    return File(File(ctx.filesDir,"offline").apply{mkdirs()},hex+".audio")
}
